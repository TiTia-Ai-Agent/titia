"""All API routes. Scopes: 'chat' keys may use CHAT_PATHS; everything else needs an admin key.

Groups:
  /v1/*   agent API: chat (web app), OpenAI-compatible chat/completions, runs, sessions, memory, skills, approvals
  /api/*  dashboard API: settings, model connections and keys, API keys, jobs, MCP, tools, channels, analytics, logs
"""
import hmac
import json
import re
import threading
import time
import uuid

from .. import approvals, config, governance, mcp, scheduler, security, store, tools
from ..agent import llm, loop
from ..gateway import commands, manager, pairing
from ..gateway.whatsapp import WhatsApp
from ..memory import files, sessions
from ..models import catalog, connections, discover, usage
from ..models.client import estimate_tokens
from ..skills import loader
from . import accounts, auth, state

OWNER = config.OWNER
ROUTES = []
VERSION = config.VERSION

# What a 'chat' key may touch. Method is checked in the route table too.
CHAT_PATHS = ("/v1/models", "/v1/chat", "/v1/runs", "/v1/capabilities", "/v1/sessions", "/v1/status", "/v1/memory", "/v1/skills", "/v1/commands")


def route(method, pattern, scope="admin"):
    rx = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")

    def deco(fn):
        ROUTES.append((method, rx, scope, fn))
        return fn
    return deco


def dispatch(h, method, path, query, scope):
    for m, rx, need, fn in ROUTES:
        if m != method:
            continue
        mt = rx.match(path)
        if not mt:
            continue
        if need == "admin" and scope != "admin":
            return h.err(403, "this key can chat but cannot change settings; use an admin key")
        if scope != "admin" and not path.startswith(CHAT_PATHS):
            return h.err(403, "this key cannot use that endpoint")
        if need == "admin" and method in ("POST", "PUT", "DELETE"):
            governance.log("admin", actor="owner", method=method, path=path)
        return fn(h, mt.groupdict(), query)
    h.err(404, "not found")


# ====================================================================== health / status
def _model_info():
    try:
        p = llm.get_provider()
        return {"provider": p.name, "model": getattr(p, "model", ""), "ready": True, "demo": p.name == "demo"}
    except llm.ProviderError as e:
        return {"provider": "none", "model": "", "ready": False, "problem": str(e), "demo": False}


@route("GET", "/v1/status", "chat")
def status(h, p, q):
    h.send_json(200, {**_model_info(), "agent": config.AGENT_NAME, "version": VERSION, "skills": len(loader.list_skills(OWNER)),
                      "sessions": len(sessions.list_sessions(OWNER)), "max_steps": store.get("agent.max_steps") or config.MAX_STEPS,
                      "approvals": store.get("approvals.mode"), "pending_approvals": len(approvals.list_pending()),
                      "jobs": len(scheduler.list_jobs()), "mcp": mcp.status(),
                      "telegram": manager.telegram is not None, "whatsapp": manager.whatsapp is not None})


@route("GET", "/health/detailed")
def health_detailed(h, p, q):
    import os
    h.send_json(200, {"status": "ok", "version": VERSION, "uptime_seconds": int(time.time() - (getattr(h.server, "started", 0) or time.time())),
                      "model": _model_info(), "scheduler": {"enabled": bool(store.get("cron.enabled")), "jobs": len(scheduler.list_jobs())},
                      "mcp": mcp.status(), "channels": {k: v["running"] for k, v in manager.status().items() if k in ("telegram", "whatsapp")},
                      "pending_approvals": len(approvals.list_pending()), "active_chats": len(state.ACTIVE), "pid": os.getpid()})


@route("GET", "/v1/capabilities", "chat")
def capabilities(h, p, q):
    h.send_json(200, {"name": config.AGENT_NAME, "version": VERSION, "openai_compatible": True,
                      "endpoints": ["/v1/models", "/v1/chat/completions", "/v1/runs", "/v1/sessions", "/v1/chat"],
                      "features": ["streaming", "tool_progress", "sessions", "memory", "skills", "approvals", "scheduler", "mcp", "subagents",
                                   "context_compression", "multi_key_pools", "fallback_models", "telegram", "whatsapp",
                                   "goals", "checkpoints", "personalities", "slash_commands", "skill_curator", "governance", "audit_log",
                                   "token_budget", "webhooks", "profiles", "kanban", "heartbeat", "vault", "knowledge", "dreaming", "backups", "doctor",
                                   "loop_guard", "cheap_routing", "self_check", "batch", "projects", "channel_supervisor"],
                      "toolsets": sorted(tools.toolset_map())})


# ====================================================================== chat (web app)
def _clean_text(h):
    b = h.body()
    text = str(b.get("message", "")).strip()
    if not text:
        raise ValueError("message is empty")
    if len(text) > 20000:
        raise ValueError("message is too long")
    sid = b.get("session_id")
    if sid and not sessions.get(OWNER, sid):
        raise ValueError("unknown session_id")
    return text, sid


@route("POST", "/v1/chat", "chat")
def chat(h, p, q):
    text, sid = _clean_text(h)
    h.sse_start()
    sid = sid or loop.new_session(OWNER, "web")
    h.sse("session", {"id": sid})
    cmd = commands.handle(OWNER, text, "web", sid=sid)
    if cmd:
        if cmd.new_sid:
            sid = cmd.new_sid
            h.sse("session", {"id": sid})
        if cmd.reply:
            h.sse("token", {"text": cmd.reply})
        if not cmd.run:
            return h.sse("done", {})
        text = cmd.run
    abort = state.start_chat(sid)

    def emit(ev, data):
        if not h.sse(ev, data):
            abort.set()  # the person closed the page: stop spending tokens
    try:
        loop.run_conversation(OWNER, sid, text, "web", emit=emit, abort=abort)
    finally:
        state.end_chat(sid, abort)
    h.sse("done", {})


@route("POST", "/v1/chat/stop", "chat")
def chat_stop(h, p, q):
    h.send_json(200, {"stopped": state.stop_chat(h.body().get("session_id", ""))})


# ====================================================================== OpenAI-compatible API
def _msg_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") in ("text", "input_text"))
    return ""


@route("GET", "/v1/models", "chat")
def models(h, p, q):
    info = _model_info()
    ids = ["titia"] + ([info["model"]] if info.get("model") and info["model"] != "titia" else [])
    h.send_json(200, {"object": "list", "data": [{"id": i, "object": "model", "created": 0, "owned_by": "titia"} for i in ids]})


def _prepare_openai(h):
    b = h.body()
    msgs = b.get("messages")
    if not isinstance(msgs, list) or not msgs:
        raise ValueError("messages must be a non-empty list")
    system = "\n".join(_msg_text(m.get("content")) for m in msgs if m.get("role") in ("system", "developer"))
    convo = [m for m in msgs if m.get("role") in ("user", "assistant")]
    if not convo or convo[-1]["role"] != "user":
        raise ValueError("the last message must come from the user")
    text = _msg_text(convo[-1].get("content")).strip()
    if not text:
        raise ValueError("the last user message is empty")
    sid = (h.headers.get("X-Titia-Session-Id") or h.headers.get("X-Mira-Session-Id") or "").strip()
    if sid:
        if not sessions.get(OWNER, sid):
            raise ValueError("unknown X-Titia-Session-Id")
    else:
        sid = loop.new_session(OWNER, "api")
        for m in convo[:-1]:  # the caller keeps its own history: replay it into a fresh session
            sessions.add_message(OWNER, sid, m["role"], _msg_text(m.get("content")))
    if system:
        text = f"[Instructions from the application calling you]\n{system}\n\n{text}"
    return b, sid, text


@route("POST", "/v1/chat/completions", "chat")
def chat_completions(h, p, q):
    b, sid, text = _prepare_openai(h)
    cid, created = "chatcmpl-" + uuid.uuid4().hex[:20], int(time.time())
    model = str(b.get("model") or "titia")[:80]
    abort = state.start_chat(sid)
    try:
        if not b.get("stream"):
            final = loop.run_conversation(OWNER, sid, text, "api", abort=abort)
            pt, ct = estimate_tokens(text), estimate_tokens(final)
            return h.send_json(200, {"id": cid, "object": "chat.completion", "created": created, "model": model,
                                     "choices": [{"index": 0, "message": {"role": "assistant", "content": final}, "finish_reason": "stop"}],
                                     "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct},
                                     "x_titia_session_id": sid}, extra={"X-Titia-Session-Id": sid})

        def chunk(delta, finish=None):
            return json.dumps({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                               "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], "x_titia_session_id": sid})
        h.sse_start()
        h.sse("", chunk({"role": "assistant", "content": ""}), raw=True)

        def emit(ev, data):
            ok = True
            if ev == "token":
                ok = h.sse("", chunk({"content": data["text"]}), raw=True)
            elif ev in ("tool", "tool_result", "approval", "subagent"):
                ok = h.sse("titia.tool.progress", {"event": ev, **data})  # OpenAI clients ignore unknown event names
            if not ok:
                abort.set()
        loop.run_conversation(OWNER, sid, text, "api", emit=emit, abort=abort)
        h.sse("", chunk({}, "stop"), raw=True)
        h.sse("", "[DONE]", raw=True)
    finally:
        state.end_chat(sid, abort)


# ====================================================================== runs (background turns you can watch later)
@route("POST", "/v1/runs", "chat")
def runs_create(h, p, q):
    text, sid = _clean_text(h)
    sid = sid or loop.new_session(OWNER, "api")
    run = state.new_run(sid)

    def work():
        abort = state.start_chat(sid)
        run.abort = abort
        try:
            final = loop.run_conversation(OWNER, sid, text, "api", emit=run.emit, abort=abort)
            run.finish("stopped" if abort.is_set() else "completed", final)
        except Exception as e:  # noqa: BLE001
            run.finish("failed", str(e))
        finally:
            state.end_chat(sid, abort)
    threading.Thread(target=work, daemon=True).start()
    h.send_json(202, {"run_id": run.id, "session_id": sid, "status": "running"})


def _run(p):
    r = state.RUNS.get(p["id"])
    if not r:
        raise LookupError
    return r


@route("GET", "/v1/runs/{id}", "chat")
def runs_get(h, p, q):
    try:
        h.send_json(200, _run(p).public())
    except LookupError:
        h.err(404, "no such run")


@route("GET", "/v1/runs/{id}/events", "chat")
def runs_events(h, p, q):
    try:
        run = _run(p)
    except LookupError:
        return h.err(404, "no such run")
    h.sse_start()
    i = 0
    while not h.gone.is_set():
        with run.cond:
            while i >= len(run.events) and run.status == "running":
                run.cond.wait(15)
                if i >= len(run.events) and run.status == "running" and not h.sse("ping", {}):
                    return
            batch, i = run.events[i:], len(run.events)
        for e in batch:
            if not h.sse(e["event"], e["data"]):
                return
        if run.status != "running" and i >= len(run.events):
            return


@route("POST", "/v1/runs/{id}/stop", "chat")
def runs_stop(h, p, q):
    try:
        r = _run(p)
    except LookupError:
        return h.err(404, "no such run")
    r.abort.set()
    h.send_json(200, {"ok": True})


# ====================================================================== approvals
@route("GET", "/v1/approvals")
def approvals_list(h, p, q):
    h.send_json(200, {"pending": approvals.list_pending()})


@route("POST", "/v1/approvals/{id}")
def approvals_answer(h, p, q):
    b = h.body()
    ok = approvals.resolve(p["id"], bool(b.get("approve")), remember=bool(b.get("remember")))
    h.send_json(200 if ok else 404, {"ok": ok} if ok else {"error": "that request is no longer waiting"})


# ====================================================================== sessions
@route("GET", "/v1/sessions", "chat")
def sessions_list(h, p, q):
    h.send_json(200, {"sessions": sessions.list_sessions(OWNER, exclude=None if q.get("all") else "batch")})


@route("POST", "/v1/sessions", "chat")
def sessions_new(h, p, q):
    h.send_json(200, {"id": loop.new_session(OWNER, "web")})


@route("GET", "/v1/sessions/search", "chat")
def sessions_search(h, p, q):
    h.send_json(200, {"matches": sessions.search(OWNER, q.get("q", ""), limit=min(int(q.get("limit") or 20), 50))})


def _sess(p):
    s = sessions.get(OWNER, p["id"])
    if not s:
        raise LookupError
    return s


@route("GET", "/v1/sessions/{id}", "chat")
def sessions_get(h, p, q):
    try:
        s = _sess(p)
    except LookupError:
        return h.err(404, "no such session")
    h.send_json(200, {"session": {k: s[k] for k in ("id", "title", "platform", "turns", "updated")},
                      "messages": sessions.ui_messages(OWNER, p["id"]), "running": p["id"] in state.ACTIVE})


@route("PATCH", "/v1/sessions/{id}", "chat")
def sessions_rename(h, p, q):
    try:
        _sess(p)
    except LookupError:
        return h.err(404, "no such session")
    sessions.rename(OWNER, p["id"], str(h.body().get("title", "")))
    h.send_json(200, {"ok": True})


@route("DELETE", "/v1/sessions/{id}", "chat")
def sessions_delete(h, p, q):
    sessions.delete(OWNER, p["id"])
    h.send_json(200, {"ok": True})


@route("POST", "/v1/sessions/{id}/fork", "chat")
def sessions_fork(h, p, q):
    try:
        _sess(p)
    except LookupError:
        return h.err(404, "no such session")
    h.send_json(200, {"id": sessions.fork(OWNER, p["id"])})


@route("GET", "/v1/sessions/{id}/export", "chat")
def sessions_export(h, p, q):
    try:
        s = _sess(p)
    except LookupError:
        return h.err(404, "no such session")
    lines = [f"# {s['title']}", ""]
    for m in sessions.ui_messages(OWNER, p["id"]):
        who = {"user": "You", "assistant": config.AGENT_NAME, "tool": "Tool"}.get(m["role"], m["role"])
        lines += [f"**{who}:** {m['content']}", ""]
    h.send_bytes(200, security.redact("\n".join(lines)).encode(), "text/markdown; charset=utf-8",
                 {"Content-Disposition": f'attachment; filename="titia-{p["id"]}.md"'})


# ====================================================================== memory & skills
@route("GET", "/v1/memory", "chat")
def memory_get(h, p, q):
    h.send_json(200, {"files": {n: {"text": files.read(OWNER, n), "cap": c} for n, c in files.CAPS.items()}})


@route("PUT", "/v1/memory/{name}")
def memory_put(h, p, q):
    files.write(OWNER, p["name"], str(h.body().get("text", "")))
    h.send_json(200, {"ok": True, "note": "Saved. The agent sees it from the next conversation."})


@route("GET", "/v1/skills", "chat")
def skills_list(h, p, q):
    h.send_json(200, {"skills": loader.list_skills(OWNER)})


@route("GET", "/v1/skills/{name}", "chat")
def skills_get(h, p, q):
    h.send_json(200, {"name": p["name"], "content": loader.read(OWNER, p["name"])})


@route("DELETE", "/v1/skills/{name}")
def skills_delete(h, p, q):
    h.send_json(200, loader.delete(OWNER, p["name"], agent_only=False))


# ====================================================================== settings
ALLOWED_SETTINGS = {"model", "fallbacks", "approvals", "command_allowlist", "toolsets", "terminal", "delegation", "compression",
                    "mcp_servers", "security", "channels", "cron", "scheduler", "agent", "kanban"}


def _validate(ch):
    unknown = set(ch) - ALLOWED_SETTINGS
    if unknown:
        raise ValueError("unknown setting: " + ", ".join(sorted(unknown)))
    kb = ch.get("kanban") or {}
    for k, lo, hi in (("max_workers", 1, 6), ("max_retries", 1, 10)):
        if k in kb and not lo <= int(kb[k]) <= hi:
            raise ValueError(f"kanban.{k} must be between {lo} and {hi}")
    ag = ch.get("agent") or {}
    if "cheap_max_chars" in ag and not 20 <= int(ag["cheap_max_chars"]) <= 2000:
        raise ValueError("agent.cheap_max_chars must be between 20 and 2000")
    cheap = ag.get("cheap")
    if cheap and (cheap.get("connection") or cheap.get("model")):
        from .. import models as _m  # noqa: F401
        from ..models import connections as _c
        if not (cheap.get("connection") and cheap.get("model")) or not _c.get(cheap["connection"]):
            raise ValueError("agent.cheap needs a model and one of your connections")
    a = ch.get("approvals") or {}
    if "mode" in a and a["mode"] not in ("manual", "off"):
        raise ValueError("approvals.mode must be manual or off")
    if "cron_mode" in a and a["cron_mode"] not in ("deny", "approve"):
        raise ValueError("approvals.cron_mode must be deny or approve")
    if "timeout" in a and not 10 <= float(a["timeout"]) <= 3600:
        raise ValueError("approvals.timeout must be between 10 and 3600 seconds")
    for key, lo, hi in (("delegation.max_concurrent_children", 1, 8), ("delegation.max_spawn_depth", 1, 2), ("delegation.max_iterations", 1, 90),
                        ("delegation.child_timeout_seconds", 10, 3600), ("terminal.timeout", 1, 600), ("compression.keep_last", 4, 40),
                        ("compression.threshold", 0.2, 0.9), ("agent.max_steps", 0, 200), ("agent.nudge_every", 0, 100)):
        sec, name = key.split(".")
        if name in (ch.get(sec) or {}):
            v = float(ch[sec][name])
            if not lo <= v <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
    known = set(tools.toolset_map()) | {"web", "file", "terminal", "code", "memory", "skills", "history", "todo", "clarify", "delegation", "cron", "messaging", "mcp", "knowledge"}
    for plat, lst in (ch.get("toolsets") or {}).items():
        if not isinstance(lst, list) or any(t not in known for t in lst):
            raise ValueError(f"toolsets.{plat} must be a list of known toolsets")
    if "command_allowlist" in ch and (not isinstance(ch["command_allowlist"], list) or len(ch["command_allowlist"]) > 200):
        raise ValueError("command_allowlist must be a list")
    for pat in ch.get("command_allowlist") or []:
        if security.command_verdict(str(pat).replace("*", "x"))[0] == "block":
            raise ValueError(f"'{pat}' can never be allowed (it is on the permanent block list)")
    for name, cfg in (ch.get("mcp_servers") or {}).items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", name):
            raise ValueError("MCP server names use letters, numbers, - and _")
        if not isinstance(cfg, dict) or not (cfg.get("command") or cfg.get("url")):
            raise ValueError(f"MCP server '{name}' needs a command or a url")
    m = ch.get("model") or {}
    for entry in [m] + list(ch.get("fallbacks") or []):
        if entry.get("connection") and not connections.get_public(entry["connection"]):
            raise ValueError("that model connection does not exist")


@route("GET", "/api/config")
def config_get(h, p, q):
    h.send_json(200, {"settings": store.all(), "toolsets_available": tools.toolset_map()})


@route("PUT", "/api/config")
def config_put(h, p, q):
    ch = h.body()
    _validate(ch)
    store.update(ch)
    if "mcp_servers" in ch:
        threading.Thread(target=mcp.reload, daemon=True).start()
    if "channels" in ch:
        threading.Thread(target=manager.start, daemon=True).start()
    h.send_json(200, {"settings": store.all()})


@route("GET", "/api/secrets")
def secrets_get(h, p, q):
    h.send_json(200, {"secrets": store.secret_overview()})


@route("PUT", "/api/secrets")
def secrets_put(h, p, q):
    b = h.body()
    store.secret_set(str(b.get("name", "")), str(b.get("value", "")))
    if str(b.get("name", "")).startswith(("TELEGRAM", "WHATSAPP")):
        threading.Thread(target=manager.start, daemon=True).start()
    h.send_json(200, {"secrets": store.secret_overview()})


# ====================================================================== model connections
@route("GET", "/api/providers")
def providers(h, p, q):
    h.send_json(200, {"providers": catalog.PROVIDERS, "free_examples": catalog.EXAMPLE_FREE, "strategies": list(connections.STRATEGIES)})


@route("GET", "/api/connections")
def conns(h, p, q):
    h.send_json(200, {"connections": connections.list_public()})


@route("POST", "/api/connections")
def conns_add(h, p, q):
    b = h.body()
    cid = connections.add(str(b.get("provider", "custom")), label=str(b.get("label", "")), base_url=str(b.get("base_url", "")),
                          api_key=str(b.get("api_key", "")), strategy=str(b.get("strategy", "fill_first")), extra_body=b.get("extra_body"))
    h.send_json(200, {"id": cid, "connection": connections.get_public(cid)})


def _conn(p):
    c = connections.get_public(p["id"])
    if not c:
        raise LookupError
    return c


@route("PATCH", "/api/connections/{id}")
def conns_patch(h, p, q):
    try:
        _conn(p)
    except LookupError:
        return h.err(404, "no such connection")
    b = h.body()
    connections.update(p["id"], **{k: b[k] for k in ("label", "base_url", "strategy", "extra_body") if k in b})
    h.send_json(200, {"connection": connections.get_public(p["id"])})


@route("DELETE", "/api/connections/{id}")
def conns_delete(h, p, q):
    used = [e for e in [store.get("model")] + (store.get("fallbacks") or []) if e.get("connection") == p["id"]]
    if used:
        raise ValueError("this connection is the current model or a fallback; change that first")
    connections.remove(p["id"])
    h.send_json(200, {"ok": True})


@route("POST", "/api/connections/{id}/keys")
def conns_key_add(h, p, q):
    try:
        _conn(p)
    except LookupError:
        return h.err(404, "no such connection")
    b = h.body()
    connections.add_key(p["id"], str(b.get("api_key", "")), str(b.get("label", "")))
    h.send_json(200, {"connection": connections.get_public(p["id"])})


@route("DELETE", "/api/connections/{id}/keys/{kid}")
def conns_key_del(h, p, q):
    connections.remove_key(p["id"], p["kid"])
    h.send_json(200, {"connection": connections.get_public(p["id"])})


@route("POST", "/api/connections/{id}/reset")
def conns_reset(h, p, q):
    connections.reset(p["id"])
    h.send_json(200, {"connection": connections.get_public(p["id"])})


@route("GET", "/api/connections/{id}/models")
def conns_models(h, p, q):
    try:
        _conn(p)
    except LookupError:
        return h.err(404, "no such connection")
    try:
        ms = discover.list_models(p["id"])
    except Exception as e:  # noqa: BLE001
        return h.send_json(200, {"models": [], "error": security.redact(str(e))})
    h.send_json(200, {"models": ms, "free_count": sum(1 for m in ms if m["free"])})


@route("POST", "/api/connections/{id}/test")
def conns_test(h, p, q):
    try:
        _conn(p)
    except LookupError:
        return h.err(404, "no such connection")
    model = str(h.body().get("model", "")).strip()
    if not model:
        raise ValueError("choose a model to test")
    h.send_json(200, discover.test(p["id"], model))


# ====================================================================== sign in with user name + password
def login(h):
    """POST /api/login {username, password} -> {token}. The only API route that needs no key."""
    b = h.body()
    try:
        token, exp = accounts.login(str(b.get("username", "")), str(b.get("password", "")), h.client_ip())
    except PermissionError as e:
        governance.log("login_blocked", actor="visitor", ip=h.client_ip())
        return h.err(429, str(e))
    except ValueError as e:
        governance.log("login_failed", actor="visitor", ip=h.client_ip())
        return h.err(401, str(e))
    governance.log("login", actor="owner", ip=h.client_ip())
    h.send_json(200, {"token": token, "expires": exp, "username": accounts.username()})


@route("POST", "/api/logout")
def logout(h, p, q):
    accounts.logout(h.token())
    h.send_json(200, {"ok": True})


@route("GET", "/api/account")
def account_get(h, p, q):
    h.send_json(200, {"username": accounts.username(), "has_password": accounts.exists()})


@route("POST", "/api/account/password")
def account_password(h, p, q):
    b = h.body()
    if accounts.exists() and not accounts.verify_current(str(b.get("current", ""))):
        raise ValueError("the current password is wrong")
    user = accounts.set_password(str(b.get("new", "")), str(b.get("username", "")).strip() or None)
    h.send_json(200, {"ok": True, "username": user, "note": "Every browser was signed out. Sign in again with the new password."})


@route("POST", "/api/account/reset")
def account_reset(h, p, q):
    """For `sudo titia password`: a new random password. Needs the master key, not a browser session."""
    if not hmac.compare_digest(h.token(), config.api_key()):
        return h.err(403, "run this on the server with: sudo titia password")
    b = h.body()
    name = str(b.get("username", "")).strip() or None
    chosen = str(b.get("password", ""))
    if chosen:                                   # `titia password set`: the owner typed one
        h.send_json(200, {"username": accounts.set_password(chosen, name)})
    else:
        user, pw = accounts.reset(name)
        h.send_json(200, {"username": user, "password": pw})


# ====================================================================== API keys
@route("GET", "/api/keys")
def keys_list(h, p, q):
    h.send_json(200, {"keys": auth.list_keys()})


@route("POST", "/api/keys")
def keys_create(h, p, q):
    b = h.body()
    key, row = auth.create(str(b.get("name", "")), str(b.get("scope", "chat")))
    h.send_json(200, {"key": key, "info": row, "note": "Copy it now. It is not shown again."})


@route("DELETE", "/api/keys/{id}")
def keys_delete(h, p, q):
    h.send_json(200, {"ok": auth.revoke(p["id"])})


# ====================================================================== jobs
@route("GET", "/api/jobs")
def jobs_list(h, p, q):
    h.send_json(200, {"jobs": scheduler.list_jobs(), "timezone": store.get("scheduler.timezone"), "enabled": store.get("cron.enabled")})


@route("POST", "/api/jobs")
def jobs_create(h, p, q):
    b = h.body()
    j = scheduler.create(str(b.get("prompt", "")), str(b.get("schedule", "")), str(b.get("name", "")), str(b.get("deliver") or "local"),
                         b.get("skills") or [])
    h.send_json(200, {"job": j})


@route("PATCH", "/api/jobs/{id}")
def jobs_patch(h, p, q):
    h.send_json(200, {"job": scheduler.update(p["id"], **h.body())})


@route("DELETE", "/api/jobs/{id}")
def jobs_delete(h, p, q):
    h.send_json(200, {"ok": scheduler.remove(p["id"])})


@route("POST", "/api/jobs/{id}/run")
def jobs_run(h, p, q):
    if not scheduler.get(p["id"]):
        return h.err(404, "no such job")
    threading.Thread(target=scheduler._safe_run, args=(p["id"],), daemon=True).start()
    h.send_json(202, {"ok": True})


@route("GET", "/api/jobs/{id}/output")
def jobs_output(h, p, q):
    folder = config.DATA_DIR / "cron_output" / re.sub(r"[^a-f0-9]", "", p["id"])
    outs = sorted(folder.glob("*.md")) if folder.exists() else []
    h.send_json(200, {"runs": [{"file": f.name, "text": security.redact(f.read_text(encoding="utf-8"))[:6000]} for f in outs[-5:][::-1]]})


# ====================================================================== tools, MCP, analytics, logs
@route("GET", "/api/toolsets")
def toolsets(h, p, q):
    h.send_json(200, {"toolsets": tools.toolset_map(), "enabled": store.get("toolsets"), "approvals": store.get("approvals")})


@route("GET", "/api/mcp")
def mcp_status(h, p, q):
    h.send_json(200, {"servers": mcp.status(), "config": store.get("mcp_servers")})


@route("POST", "/api/mcp/reload")
def mcp_reload(h, p, q):
    h.send_json(200, {"servers": mcp.reload()})


@route("GET", "/api/analytics")
def analytics(h, p, q):
    h.send_json(200, usage.summary(max(1, min(int(q.get("days") or 7), 90))))


@route("GET", "/api/logs")
def logs(h, p, q):
    items = list(state.LOGS)[-min(int(q.get("limit") or 200), 500):]
    h.send_json(200, {"logs": [{**i, "msg": security.redact(i["msg"])} for i in items]})


# ====================================================================== channels
@route("GET", "/api/channels")
def channels(h, p, q):
    h.send_json(200, manager.status())


@route("POST", "/api/pairing/approve")
def pairing_approve(h, p, q):
    b = h.body()
    user = pairing.approve(str(b.get("platform", "")), str(b.get("code", "")))
    h.send_json(200, {"ok": True, "user": user, "pairing": pairing.overview()})


@route("POST", "/api/pairing/deny")
def pairing_deny(h, p, q):
    b = h.body()
    h.send_json(200, {"ok": pairing.deny(str(b.get("platform", "")), str(b.get("code", ""))), "pairing": pairing.overview()})


@route("POST", "/api/pairing/revoke")
def pairing_revoke(h, p, q):
    b = h.body()
    h.send_json(200, {"ok": pairing.revoke(str(b.get("platform", "")), str(b.get("user", ""))), "pairing": pairing.overview()})


# ====================================================================== webhooks (no API key: they have their own checks)
def telegram_webhook(h):
    secret = store.secret("TELEGRAM_WEBHOOK_SECRET")
    tg = manager.telegram
    if not (secret and tg):
        return h.err(404, "not found")
    if not hmac.compare_digest(h.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), secret):
        return h.err(401, "bad secret")
    update = h.body()
    h.send_json(200, {"ok": True})  # answer fast; work in the background
    threading.Thread(target=tg._safe, args=(update,), daemon=True).start()


def whatsapp_webhook(h, method, query):
    if method == "GET":
        ch = WhatsApp.verify(query)
        if ch is None:
            return h.err(403, "verification failed")
        return h.send_bytes(200, ch.encode(), "text/plain")
    if method != "POST":
        return h.err(405, "method not allowed")
    raw = h.raw_body()
    if not WhatsApp.signature_ok(raw, h.headers.get("X-Hub-Signature-256", "")):
        return h.err(401, "bad signature")
    wa = manager.whatsapp
    if not wa:
        return h.send_json(200, {"ok": True, "ignored": "whatsapp is off"})
    try:
        payload = json.loads(raw)
    except ValueError:
        return h.err(400, "bad json")
    h.send_json(200, {"ok": True})

    def work():
        try:
            wa.handle_webhook(payload)
        except Exception as e:  # noqa: BLE001
            state.log("error", f"whatsapp: {e}")
    threading.Thread(target=work, daemon=True).start()
