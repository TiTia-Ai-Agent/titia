"""Routes added in version 4: commands, personalities, goals, checkpoints, workspace files and project notes.
More groups are added further down as the other v4 features land."""
import pathlib

from .. import backup, batch, checkpoints, config, doctor, governance, heartbeat, hooks, kanban, knowledge, profiles, projects, store, tools, vault
from ..agent import dream, goals, personas, prompt
from ..gateway import commands
from ..memory import files, sessions
from ..skills import curator, loader
from .routes import OWNER, route


def _ws():
    return tools.Ctx(OWNER, "dash", "web").workspace


# ---------------------------------------------------------------- commands and per-chat state
@route("GET", "/v1/commands", "chat")
def commands_list(h, p, q):
    h.send_json(200, {"commands": commands.catalog()})


@route("GET", "/v1/sessions/{sid}/state", "chat")
def session_state(h, p, q):
    if not sessions.get(OWNER, p["sid"]):
        return h.err(404, "unknown session")
    h.send_json(200, {"goal": goals.get(OWNER, p["sid"]), "personality": personas.get_active(OWNER, p["sid"]),
                             "project": projects.active(OWNER, p["sid"])})


# ---------------------------------------------------------------- personalities
@route("GET", "/api/personas")
def personas_list(h, p, q):
    h.send_json(200, {"personas": personas.all_presets(), "default": store.get("agent.personality") or ""})


@route("PUT", "/api/personas/{name}")
def personas_save(h, p, q):
    personas.save_custom(p["name"], str(h.body().get("text", "")))
    h.send_json(200, {"ok": True})


@route("DELETE", "/api/personas/{name}")
def personas_delete(h, p, q):
    personas.delete_custom(p["name"])
    if (store.get("agent.personality") or "") == p["name"]:
        store.update({"agent": {"personality": ""}})
    h.send_json(200, {"ok": True})


@route("PUT", "/api/personas-default")
def personas_default(h, p, q):
    name = str(h.body().get("name", "")).strip().lower()
    if name in personas.OFF:
        name = ""
    elif name not in personas.all_presets():
        raise ValueError("unknown personality")
    store.update({"agent": {"personality": name}})
    h.send_json(200, {"ok": True, "default": name})


# ---------------------------------------------------------------- project notes (AGENTS.md)
@route("GET", "/api/context")
def context_get(h, p, q):
    f = _ws() / "AGENTS.md"
    text = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
    h.send_json(200, {"name": "AGENTS.md", "text": text, "cap": prompt.CONTEXT_CAP,
                      "note": "Read at the start of every new conversation."})


@route("PUT", "/api/context")
def context_put(h, p, q):
    text = str(h.body().get("text", ""))
    if len(text) > 20000:
        raise ValueError("that is too long; keep it under about 4000 characters")
    bad = files.scan(text)
    if bad:
        raise ValueError(bad)
    f = _ws() / "AGENTS.md"
    if text.strip():
        f.write_text(text, encoding="utf-8")
    elif f.exists():
        f.unlink()
    h.send_json(200, {"ok": True, "cut": len(text.strip()) > prompt.CONTEXT_CAP})


# ---------------------------------------------------------------- checkpoints
@route("GET", "/api/checkpoints")
def cp_list(h, p, q):
    h.send_json(200, {"enabled": checkpoints.enabled(), "items": checkpoints.list_all(OWNER),
                      "size": checkpoints.size(OWNER), "keep": int(store.get("checkpoints.keep") or checkpoints.KEEP)})


@route("POST", "/api/checkpoints")
def cp_take(h, p, q):
    label = str(h.body().get("label") or "saved by you")[:120]
    snap = checkpoints.take(OWNER, _ws(), label, force=True)
    h.send_json(200, {"ok": True, "id": snap["id"]})


@route("GET", "/api/checkpoints/{ref}/diff")
def cp_diff(h, p, q):
    h.send_json(200, checkpoints.diff(OWNER, _ws(), p["ref"]))


@route("POST", "/api/checkpoints/{ref}/restore")
def cp_restore(h, p, q):
    path = h.body().get("path") or None
    h.send_json(200, {"ok": True, **checkpoints.restore(OWNER, _ws(), p["ref"], path)})


@route("POST", "/api/checkpoints-prune")
def cp_prune(h, p, q):
    h.send_json(200, {"ok": True, **checkpoints.prune(OWNER)})


# ---------------------------------------------------------------- workspace browser (read only)
def _inside(rel):
    base = _ws().resolve()
    t = (base / (rel or ".")).resolve()
    if t != base and base not in t.parents:
        raise ValueError("outside the workspace")
    return base, t


@route("GET", "/api/workspace")
def ws_list(h, p, q):
    base, t = _inside(q.get("path", ""))
    if not t.is_dir():
        raise ValueError("not a folder")
    items = []
    for e in sorted(t.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
        if e.name in checkpoints.SKIP_DIRS or e.is_symlink():
            continue
        items.append({"name": e.name, "dir": e.is_dir(), "size": e.stat().st_size if e.is_file() else 0})
    h.send_json(200, {"path": str(t.relative_to(base)) if t != base else "", "items": items})


@route("GET", "/api/workspace/file")
def ws_file(h, p, q):
    base, t = _inside(q.get("path", ""))
    if not t.is_file() or t.is_symlink():
        raise ValueError("not a file")
    if t.stat().st_size > 400_000:
        raise ValueError("file is larger than 400 KB")
    h.send_json(200, {"path": str(t.relative_to(base)), "text": t.read_text(encoding="utf-8", errors="replace")})


# ---------------------------------------------------------------- skills and the curator
@route("GET", "/api/skills")
def skills_overview(h, p, q):
    h.send_json(200, curator.status(OWNER))


@route("POST", "/api/skills")
def skills_create(h, p, q):
    b = h.body()
    out = loader.create(OWNER, str(b.get("name", "")), str(b.get("content", "")), agent_created=False)
    h.send_json(200, out)


@route("PUT", "/api/skills/{name}")
def skills_edit(h, p, q):
    out = loader.edit(OWNER, p["name"], str(h.body().get("content", "")))
    curator.record(OWNER, p["name"], "patch")
    h.send_json(200, out)


@route("POST", "/api/skills/{name}/pin")
def skills_pin(h, p, q):
    h.send_json(200, curator.pin(OWNER, p["name"], bool(h.body().get("pinned", True))))


@route("POST", "/api/skills/{name}/archive")
def skills_archive(h, p, q):
    h.send_json(200, curator.archive(OWNER, p["name"]))


@route("POST", "/api/skills/{name}/restore")
def skills_restore(h, p, q):
    h.send_json(200, curator.restore(OWNER, p["name"]))


@route("POST", "/api/curator/run")
def curator_run(h, p, q):
    b = h.body()
    h.send_json(200, curator.run(OWNER, dry_run=bool(b.get("dry_run")), consolidate=b.get("consolidate")))


@route("POST", "/api/curator/prune")
def curator_prune(h, p, q):
    h.send_json(200, curator.prune(OWNER, float(h.body().get("older_than_days") or 180)))


@route("POST", "/api/curator/backup")
def curator_backup(h, p, q):
    h.send_json(200, {"ok": True, "name": curator.backup(OWNER, "manual")})


@route("POST", "/api/curator/rollback")
def curator_rollback(h, p, q):
    h.send_json(200, curator.rollback(OWNER, str(h.body().get("name", ""))))


# ---------------------------------------------------------------- governance: autonomy, rules, budget, audit
def _gov_state():
    return {"autonomy": governance.level(), "levels": list(governance.LEVELS), "rules": governance.rules(),
            "budget": governance.budget_status(), "audit": {"enabled": bool(store.get("governance.audit", True)),
                                                           **governance.verify()}}


@route("GET", "/api/governance")
def gov_get(h, p, q):
    h.send_json(200, _gov_state())


@route("PUT", "/api/governance")
def gov_put(h, p, q):
    b = h.body()
    ch = {}
    if "autonomy" in b:
        if b["autonomy"] not in governance.LEVELS:
            raise ValueError("autonomy must be observer, supervised or full")
        ch.setdefault("governance", {})["autonomy"] = b["autonomy"]
    if "audit" in b:
        ch.setdefault("governance", {})["audit"] = bool(b["audit"])
    if "rules" in b:
        ch.setdefault("governance", {})["rules"] = governance.validate_rules(b["rules"])
    if "budget" in b:
        bd = b["budget"] or {}
        cap = int(bd.get("monthly_tokens", store.get("budget.monthly_tokens") or 0))
        warn = float(bd.get("warn_at", store.get("budget.warn_at") or 0.8))
        if not 0 <= cap <= 10**12 or not 0.1 <= warn <= 1:
            raise ValueError("monthly_tokens must be 0 (no cap) or a positive number; warn_at between 0.1 and 1")
        ch["budget"] = {"monthly_tokens": cap, "warn_at": warn}
    store.update(ch)
    governance.log("settings", actor="owner", changed=sorted(b))
    h.send_json(200, {"ok": True, **_gov_state()})


@route("GET", "/api/audit")
def audit_list(h, p, q):
    n = max(1, min(int(q.get("n") or 100), 500))
    h.send_json(200, {"items": governance.tail(n, q.get("kind") or None, int(q.get("offset") or 0))})


@route("GET", "/api/audit/verify")
def audit_verify(h, p, q):
    h.send_json(200, governance.verify())


@route("GET", "/api/audit/export")
def audit_export(h, p, q):
    f = governance._log_file()
    data = b"".join(a.read_bytes() for a in sorted(f.parent.glob("audit-*.log"))) + (f.read_bytes() if f.exists() else b"")
    h.send_bytes(200, data, "application/x-ndjson", {"Content-Disposition": 'attachment; filename="titia-audit.jsonl"'})


# ---------------------------------------------------------------- hooks and webhooks
def _hooks_state():
    return {"events": hooks.EVENTS,
            "outbound": [{k: v for k, v in o.items()} for o in hooks.outbound()],
            "inbound": [{**i, "path": f"/hooks/{i['name']}"} for i in hooks.inbound()],
            "shell": hooks.shell_rules(), "files": hooks.list_files(OWNER),
            "deliveries": list(hooks.DELIVERIES)[:40]}


@route("GET", "/api/hooks")
def hooks_get(h, p, q):
    h.send_json(200, _hooks_state())


@route("POST", "/api/hooks/outbound")
def hooks_out_add(h, p, q):
    b = h.body()
    h.send_json(200, {"ok": True, **hooks.add_outbound(str(b.get("url", "")), b.get("events") or ["agent:end"]),
                      "note": "Copy the secret now; it is shown only once."})


@route("DELETE", "/api/hooks/outbound/{hid}")
def hooks_out_del(h, p, q):
    hooks.remove_outbound(p["hid"])
    h.send_json(200, {"ok": True})


@route("POST", "/api/hooks/outbound/{hid}/test")
def hooks_out_test(h, p, q):
    h.send_json(200, hooks.send_test(p["hid"]))


@route("POST", "/api/hooks/inbound")
def hooks_in_add(h, p, q):
    b = h.body()
    out = hooks.add_inbound(str(b.get("name", "")), str(b.get("prompt", "")), b.get("toolsets"), str(b.get("deliver") or ""))
    h.send_json(200, {"ok": True, **out, "note": "Copy the secret now; it is shown only once."})


@route("POST", "/api/hooks/inbound/{name}/rotate")
def hooks_in_rotate(h, p, q):
    h.send_json(200, {"ok": True, **hooks.rotate_inbound(p["name"])})


@route("DELETE", "/api/hooks/inbound/{name}")
def hooks_in_del(h, p, q):
    hooks.remove_inbound(p["name"])
    h.send_json(200, {"ok": True})


@route("PUT", "/api/hooks/shell")
def hooks_shell(h, p, q):
    h.send_json(200, {"ok": True, "rules": hooks.set_shell(h.body().get("rules") or [])})


@route("POST", "/api/hooks/files/{name}/{state}")
def hooks_file(h, p, q):
    if p["state"] not in ("enable", "disable"):
        raise ValueError("use enable or disable")
    h.send_json(200, hooks.enable_file(OWNER, p["name"], p["state"] == "enable"))


def inbound_hook(h, name):
    """Public endpoint. Safety comes from the signature, not from an API key."""
    status, body = hooks.handle_inbound(name.strip("/"), h.raw_body(), h.headers)
    h.send_json(status, body)


# ---------------------------------------------------------------- profiles (your team)
def _profile_fields(b):
    keys = ("title", "role", "color", "toolsets", "monthly_tokens", "model", "reports_to")
    return {k: b[k] for k in keys if k in b}


@route("GET", "/api/profiles")
def profiles_list(h, p, q):
    use = profiles.usage_summary()
    rows = [{**r, "used_tokens": use[r["name"]]["used"]} for r in profiles.list_all()]
    h.send_json(200, {"profiles": rows, "templates": {k: {"title": v["title"], "toolsets": v["toolsets"], "soul": v["soul"]}
                                                       for k, v in profiles.TEMPLATES.items()},
                      "toolsets": sorted(set(tools.toolset_map()) - {"core", "kanban"}), "chart": profiles.org_chart()})


@route("POST", "/api/profiles")
def profiles_create(h, p, q):
    b = h.body()
    row = profiles.create(b.get("name"), template=b.get("template"), soul=b.get("soul"), **_profile_fields(b))
    governance.log("profile", actor="owner", action="create", name=row["name"])
    h.send_json(200, {"ok": True, "profile": row})


@route("GET", "/api/profiles/{name}")
def profiles_get(h, p, q):
    row = profiles.get(p["name"])
    if not row:
        return h.err(404, "no such profile")
    h.send_json(200, {"profile": row, "soul": profiles.soul(p["name"]), "used_tokens": governance.used(profiles.uid_of(p["name"]))})


@route("PUT", "/api/profiles/{name}")
def profiles_update(h, p, q):
    b = h.body()
    row = profiles.update(p["name"], soul=b.get("soul"), **_profile_fields(b))
    h.send_json(200, {"ok": True, "profile": row})


@route("DELETE", "/api/profiles/{name}")
def profiles_delete(h, p, q):
    profiles.delete(p["name"])
    governance.log("profile", actor="owner", action="delete", name=p["name"])
    h.send_json(200, {"ok": True})


@route("POST", "/api/profiles/{name}/ask")
def profiles_ask(h, p, q):
    from ..agent import loop
    row = profiles.get(p["name"])
    if not row:
        return h.err(404, "no such profile")
    b = h.body()
    text = str(b.get("message", "")).strip()
    if not text or len(text) > 20000:
        raise ValueError("message must be 1 to 20000 characters")
    uid = profiles.uid_of(row["name"])
    sid = b.get("session_id") or loop.new_session(uid, "web")
    if not sessions.get(uid, sid):
        raise ValueError("unknown session_id")
    answer = loop.run_conversation(uid, sid, text, "web")
    h.send_json(200, {"ok": True, "answer": answer, "session_id": sid})


# ---------------------------------------------------------------- the board
@route("GET", "/api/board")
def board_get(h, p, q):
    show = q.get("archived") == "1"
    h.send_json(200, {"cards": kanban.list_cards(include_archived=show), "stats": kanban.stats(), "columns": list(kanban.STATUSES),
                      "profiles": [{"name": r["name"], "title": r["title"], "color": r["color"]} for r in profiles.list_all()]})


@route("POST", "/api/board")
def board_create(h, p, q):
    b = h.body()
    t = kanban.create(b.get("title"), b.get("body", ""), b.get("assignee", ""), b.get("parents") or [], b.get("priority", 0))
    h.send_json(200, {"ok": True, "card": t})


@route("POST", "/api/board-run")
def board_run(h, p, q):
    h.send_json(200, {"ok": True, "started": kanban.tick(force=True)})


@route("GET", "/api/board/{cid}")
def board_card(h, p, q):
    h.send_json(200, {"card": kanban.get(int(p["cid"]))})


@route("PUT", "/api/board/{cid}")
def board_update(h, p, q):
    b = h.body()
    cid = int(p["cid"])
    t = kanban.update(cid, **{k: b[k] for k in ("title", "body", "priority", "assignee") if k in b})
    if "status" in b and b["status"] != t["status"]:
        t = kanban.move(cid, b["status"])
    h.send_json(200, {"ok": True, "card": t})


@route("POST", "/api/board/{cid}/comment")
def board_comment(h, p, q):
    h.send_json(200, {"ok": True, "card": kanban.comment(int(p["cid"]), "you", h.body().get("text", ""))})


@route("DELETE", "/api/board/{cid}")
def board_delete(h, p, q):
    kanban.delete(int(p["cid"]))
    h.send_json(200, {"ok": True})


# ---------------------------------------------------------------- vault
@route("GET", "/api/vault")
def vault_list(h, p, q):
    h.send_json(200, {"secrets": vault.list_all()})


@route("PUT", "/api/vault/{name}")
def vault_put(h, p, q):
    b = h.body()
    row = vault.put(p["name"], str(b.get("value") or ""), b.get("hosts") or [], b.get("header") or "Authorization",
                    str(b["prefix"]) if "prefix" in b else "Bearer ", b.get("note", ""))
    h.send_json(200, {"ok": True, "secret": row})


@route("DELETE", "/api/vault/{name}")
def vault_delete(h, p, q):
    vault.remove(p["name"])
    h.send_json(200, {"ok": True})


# ---------------------------------------------------------------- knowledge base
@route("GET", "/api/knowledge")
def knowledge_list(h, p, q):
    h.send_json(200, {"documents": knowledge.list_docs(OWNER)})


@route("POST", "/api/knowledge")
def knowledge_add(h, p, q):
    b = h.body()
    h.send_json(200, {"ok": True, "document": knowledge.add(OWNER, b.get("name"), b.get("text"), b.get("project", ""))})


@route("GET", "/api/knowledge-search")
def knowledge_find(h, p, q):
    h.send_json(200, {"results": knowledge.search(OWNER, q.get("q", ""), q.get("limit", 5))})


@route("GET", "/api/knowledge/{did}")
def knowledge_read(h, p, q):
    h.send_json(200, knowledge.read(OWNER, int(p["did"])))


@route("DELETE", "/api/knowledge/{did}")
def knowledge_delete(h, p, q):
    knowledge.remove(OWNER, int(p["did"]))
    h.send_json(200, {"ok": True})


# ---------------------------------------------------------------- dreaming (memory tidy-up)
@route("POST", "/api/dream/propose")
def dream_propose(h, p, q):
    days = int(h.body().get("days") or 14)
    if not 1 <= days <= 90:
        raise ValueError("days must be between 1 and 90")
    h.send_json(200, dream.propose(OWNER, days))


@route("POST", "/api/dream/apply")
def dream_apply(h, p, q):
    b = h.body()
    h.send_json(200, dream.apply(OWNER, b.get("memory"), b.get("user")))


@route("GET", "/api/dream/history")
def dream_history(h, p, q):
    h.send_json(200, {"versions": dream.history(OWNER)})


@route("POST", "/api/dream/restore")
def dream_restore(h, p, q):
    dream.restore(OWNER, str(h.body().get("version", "")))
    h.send_json(200, {"ok": True})


# ---------------------------------------------------------------- heartbeat
@route("GET", "/api/heartbeat")
def heartbeat_get(h, p, q):
    text = heartbeat.read_file()
    h.send_json(200, {"config": store.get("heartbeat"), "file": text, "items": heartbeat.checklist(text), "in_hours": heartbeat.in_hours(store.get("heartbeat"))})


@route("PUT", "/api/heartbeat")
def heartbeat_put(h, p, q):
    b = h.body()
    cfg = {k: b[k] for k in ("enabled", "every_minutes", "active_from", "active_to", "deliver_to") if k in b}
    heartbeat.validate(cfg)
    if "file" in b:
        heartbeat.write_file(str(b["file"]))
    if cfg:
        store.update({"heartbeat": cfg})
    h.send_json(200, {"ok": True, "config": store.get("heartbeat")})


@route("POST", "/api/heartbeat/run")
def heartbeat_run(h, p, q):
    h.send_json(200, heartbeat.beat(force=True))


# ---------------------------------------------------------------- doctor, backups, export
@route("GET", "/api/doctor")
def doctor_run(h, p, q):
    h.send_json(200, doctor.run())


@route("GET", "/api/backups")
def backups_list(h, p, q):
    h.send_json(200, {"backups": backup.list_all()})


@route("POST", "/api/backups")
def backups_create(h, p, q):
    b = h.body()
    h.send_json(200, {"ok": True, "backup": backup.create(bool(b.get("include_secrets")), b.get("include_workspace", True) is not False, b.get("label", ""))})


@route("GET", "/api/backups/{name}/download")
def backups_download(h, p, q):
    h.send_bytes(200, backup.read_bytes(p["name"]), "application/zip", {"Content-Disposition": f'attachment; filename="{p["name"]}"'})


@route("POST", "/api/backups/{name}/verify")
def backups_verify(h, p, q):
    m = backup.verify(p["name"])
    h.send_json(200, {"ok": True, "files": len(m["files"]), "secrets_included": m.get("secrets_included")})


@route("POST", "/api/backups/{name}/restore")
def backups_restore(h, p, q):
    only = h.body().get("only")
    h.send_json(200, backup.restore(p["name"], only if isinstance(only, list) else None))


@route("DELETE", "/api/backups/{name}")
def backups_delete(h, p, q):
    backup.remove(p["name"])
    h.send_json(200, {"ok": True})


@route("GET", "/api/export/trajectories")
def export_trajectories(h, p, q):
    import json as _json
    rows = sessions.export_jsonl(OWNER)
    data = "\n".join(_json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")
    h.send_bytes(200, data, "application/x-ndjson", {"Content-Disposition": 'attachment; filename="titia-chats.jsonl"'})


# ---------------------------------------------------------------- batch mode
@route("GET", "/api/batch")
def batch_list(h, p, q):
    h.send_json(200, {"batches": batch.list_all()})


@route("POST", "/api/batch")
def batch_start(h, p, q):
    b = h.body()
    r = batch.start(b.get("prompts"), b.get("name", ""), b.get("workers", 1))
    h.send_json(200, {"ok": True, "id": r["id"], "total": len(r["items"])})


@route("GET", "/api/batch/{bid}")
def batch_get(h, p, q):
    h.send_json(200, batch.get(p["bid"]))


@route("POST", "/api/batch/{bid}/stop")
def batch_stop(h, p, q):
    batch.stop(p["bid"])
    h.send_json(200, {"ok": True})


@route("DELETE", "/api/batch/{bid}")
def batch_delete(h, p, q):
    batch.remove(p["bid"])
    h.send_json(200, {"ok": True})


@route("GET", "/api/batch/{bid}/download")
def batch_download(h, p, q):
    fmt = "csv" if q.get("format") == "csv" else "jsonl"
    data, ctype = batch.export(p["bid"], fmt)
    h.send_bytes(200, data.encode("utf-8"), ctype, {"Content-Disposition": f'attachment; filename="{p["bid"]}.{fmt}"'})


# ---------------------------------------------------------------- projects
@route("GET", "/api/projects")
def projects_list(h, p, q):
    h.send_json(200, {"projects": projects.list_all(OWNER)})


@route("PUT", "/api/projects/{name}")
def projects_save(h, p, q):
    b = h.body()
    h.send_json(200, {"ok": True, "project": projects.save(OWNER, p["name"], str(b.get("instructions", "")))})


@route("DELETE", "/api/projects/{name}")
def projects_delete(h, p, q):
    projects.delete(OWNER, p["name"])
    h.send_json(200, {"ok": True})


@route("PUT", "/api/knowledge/{did}/project")
def knowledge_move(h, p, q):
    knowledge.set_project(OWNER, int(p["did"]), str(h.body().get("project", "")))
    h.send_json(200, {"ok": True})


@route("PUT", "/v1/sessions/{sid}/project", "chat")
def session_project(h, p, q):
    if not sessions.get(OWNER, p["sid"]):
        return h.err(404, "unknown session")
    h.send_json(200, {"ok": True, "project": projects.set_active(OWNER, p["sid"], str(h.body().get("project", "")))})
