"""Tools that reach beyond one chat: subagents, scheduled jobs, outgoing messages."""
import threading
import time

from .. import scheduler, store
from ..gateway import hub
from .registry import tool

CHILD_DENY = {"delegate_task", "clarify", "memory", "send_message", "cronjob", "skill_manage"}


@tool("delegate_task",
      "Hand work to helper agents that run at the same time, each in a fresh context. Give each a clear goal and all the "
      "context it needs (it cannot see this chat). Good for research on several topics or independent sub-jobs. "
      "Returns each helper's final report.",
      {"goal": {"type": "string"}, "context": {"type": "string"},
       "tasks": {"type": "array", "items": {"type": "object"}, "description": "several tasks: [{goal, context}]"}},
      toolset="delegation")
def delegate_task(ctx, a):
    from ..agent import loop
    cfg = store.get("delegation") or {}
    if ctx.depth >= int(cfg.get("max_spawn_depth", 1)):
        raise ValueError("helpers cannot start more helpers")
    tasks = a.get("tasks") or ([{"goal": a.get("goal"), "context": a.get("context", "")}] if a.get("goal") else [])
    tasks = [t for t in tasks if isinstance(t, dict) and (t.get("goal") or "").strip()]
    if not tasks:
        raise ValueError("give a goal, or a list of tasks")
    cap = int(cfg.get("max_concurrent_children", 3))
    if len(tasks) > cap:
        raise ValueError(f"at most {cap} helpers at once; send the rest in a second call")
    enabled = ctx.enabled_toolsets() - {"delegation", "clarify", "memory", "messaging", "cron"}
    timeout = float(cfg.get("child_timeout_seconds", 600))
    results = [None] * len(tasks)

    def work(i, t):
        abort = threading.Event()
        sid = loop.new_session(ctx.uid, "delegate")
        prompt = (f"You are a helper agent. Do this one job and finish with a short report of what you did and found.\n\n"
                  f"GOAL: {t['goal']}\n\nCONTEXT: {t.get('context') or '(none)'}")

        def emit(ev, data):
            if ev == "approval":
                ctx.emit(ev, data)  # the person must still be able to approve a helper's command
            elif ev in ("tool", "tool_result"):
                ctx.emit("subagent", {"index": i, "event": ev, **data})
        done = threading.Event()
        box = {}

        def go():
            try:
                box["text"] = loop.run_conversation(ctx.uid, sid, prompt, "delegate", emit=emit, abort=abort,
                                                    cron=ctx.cron, toolsets=enabled, depth=ctx.depth + 1, deny=CHILD_DENY,
                                                    max_steps=int(cfg.get("max_iterations", 30)))
            except Exception as e:  # noqa: BLE001
                box["error"] = str(e)
            done.set()
        threading.Thread(target=go, daemon=True).start()
        end = time.time() + timeout
        while not done.wait(0.2):
            if ctx.abort.is_set() or time.time() > end:
                abort.set()
                done.wait(5)
                box.setdefault("error", "stopped" if ctx.abort.is_set() else f"took longer than {int(timeout)}s")
                break
        results[i] = {"goal": t["goal"][:100], "ok": "error" not in box, "report": box.get("text") or box.get("error", ""), "session": sid}

    ths = [threading.Thread(target=work, args=(i, t)) for i, t in enumerate(tasks)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    return {"ok": all(r["ok"] for r in results), "message": f"{len(results)} helper(s) finished", "results": results}


@tool("cronjob",
      "Schedule work for later. action: create, list, pause, resume, remove, run. schedule examples: '30m' (once), "
      "'every 2h', '0 8 * * 1-5' (cron), '2026-12-25T09:00'. deliver: local, origin (back to this chat) or telegram:CHAT_ID. "
      "The job runs in a fresh session, so the prompt must contain everything it needs.",
      {"action": {"type": "string", "enum": ["create", "list", "pause", "resume", "remove", "run"]},
       "prompt": {"type": "string"}, "schedule": {"type": "string"}, "name": {"type": "string"},
       "deliver": {"type": "string"}, "skills": {"type": "array", "items": {"type": "string"}}, "job_id": {"type": "string"}},
      ["action"], toolset="cron")
def cronjob(ctx, a):
    if ctx.cron:
        raise ValueError("scheduled jobs cannot create or change jobs")
    act = a.get("action")
    if act == "list":
        js = scheduler.list_jobs()
        return {"ok": True, "message": f"{len(js)} job(s)", "jobs": [
            {k: j[k] for k in ("id", "name", "schedule", "enabled", "deliver", "next_run", "last_status")} for j in js]}
    if act == "create":
        origin = {"platform": ctx.platform, "chat": ctx.session_id}
        j = scheduler.create(a.get("prompt"), a.get("schedule"), a.get("name", ""), a.get("deliver") or "local",
                             a.get("skills") or [], origin=origin, uid=ctx.uid)
        return {"ok": True, "message": f"Scheduled job {j['id']} ({j['schedule']})", "job_id": j["id"], "next_run": j["next_run"]}
    jid = a.get("job_id") or ""
    if act == "pause":
        scheduler.update(jid, enabled=False)
        return {"ok": True, "message": "Paused"}
    if act == "resume":
        scheduler.update(jid, enabled=True)
        return {"ok": True, "message": "Resumed"}
    if act == "remove":
        return {"ok": scheduler.remove(jid), "message": "Removed"}
    if act == "run":
        threading.Thread(target=scheduler._safe_run, args=(jid,), daemon=True).start()
        return {"ok": True, "message": "Started now"}
    raise ValueError("unknown action")


@tool("send_message",
      "Send a message to the person (or someone they named) on a connected channel. target: telegram:CHAT_ID or whatsapp:PHONE. "
      "Leave target empty to see which channels are connected.",
      {"target": {"type": "string"}, "text": {"type": "string"}}, toolset="messaging")
def send_message(ctx, a):
    if not (a.get("target") or "").strip():
        return {"ok": True, "message": "Connected channels", "channels": hub.platforms()}
    if not (a.get("text") or "").strip():
        raise ValueError("text is empty")
    return {"ok": True, "message": hub.send(a["target"], a["text"][:4000])}


@tool("ask_profile",
      "Ask one of your team profiles (a named agent with its own memory and tools) to do a job and wait for its answer. "
      "Use list_profiles first if you do not know the names. The profile cannot see this chat, so give it everything it needs.",
      {"profile": {"type": "string"}, "task": {"type": "string"}}, ["profile", "task"], toolset="delegation")
def ask_profile(ctx, a):
    from .. import profiles
    from ..agent import loop
    p = profiles.get(a.get("profile", ""))
    if not p:
        raise ValueError("no such profile. Known: " + (", ".join(x["name"] for x in profiles.list_all()) or "none"))
    if ctx.depth >= 2:
        raise ValueError("profiles cannot keep asking each other forever")
    uid = profiles.uid_of(p["name"])
    sid = loop.new_session(uid, "delegate")
    text = loop.run_conversation(uid, sid, a.get("task", ""), "delegate", emit=lambda e, d: None, abort=ctx.abort, cron=ctx.cron,
                                 depth=ctx.depth + 1, deny={"ask_profile"} if ctx.depth >= 1 else (), max_steps=30)
    return {"ok": True, "message": f"{p['title']} answered", "profile": p["name"], "answer": text, "session": sid}


@tool("list_profiles", "List your team profiles: name, role and what each can do.", {}, toolset="delegation")
def list_profiles(ctx, a):
    from .. import profiles
    rows = [{"name": p["name"], "title": p["title"], "role": p["role"], "reports_to": p["reports_to"], "tools": p["toolsets"]}
            for p in profiles.list_all()]
    return {"ok": True, "message": f"{len(rows)} profile(s)", "profiles": rows}
