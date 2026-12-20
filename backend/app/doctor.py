"""The doctor: checks that this install is healthy and says, in plain words, what to do about each problem."""
import os
import shutil
import sqlite3
import stat
import sys
import time
from contextlib import closing

from . import config, governance, store

OK, WARN, FAIL = "ok", "warn", "fail"


def _c(cid, status, title, detail="", fix=""):
    return {"id": cid, "status": status, "title": title, "detail": detail, "fix": fix}


def _dbs():
    root = config.DATA_DIR
    yield from sorted(root.glob("*.db"))
    yield from sorted(root.glob("users/*/*.db"))


def run():
    out = []
    v = sys.version_info
    out.append(_c("python", OK if v >= (3, 10) else FAIL, f"Python {v.major}.{v.minor}.{v.micro}", "", "" if v >= (3, 10) else "Install Python 3.10 or newer."))
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        out.append(_c("fts5", OK, "Search index (SQLite FTS5) works"))
    except sqlite3.Error:
        out.append(_c("fts5", FAIL, "SQLite has no FTS5", "Chat search and the knowledge base need it.", "Use a Python build with SQLite FTS5 (the python.org and Docker images have it)."))
    try:
        t = config.DATA_DIR / ".doctor"
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        t.write_text("x")
        t.unlink()
        out.append(_c("data", OK, "Data folder is writable", str(config.DATA_DIR)))
    except OSError as e:
        out.append(_c("data", FAIL, "Cannot write to the data folder", str(e), "Fix the folder's permissions."))
    from .api import accounts
    out.append(_c("account", OK if accounts.exists() else WARN,
                  f"Web sign-in is set up (user: {accounts.username()})" if accounts.exists() else "No web password yet",
                  "" if accounts.exists() else "You can still sign in with the API key.", "" if accounts.exists() else "On the server run: sudo titia password"))
    if config.HOST not in ("127.0.0.1", "localhost", "::1") and not config.TRUST_PROXY:
        out.append(_c("plainhttp", WARN, f"Open to the internet on port {config.PORT} without HTTPS",
                      "Your password and chats travel unencrypted on this address.", "Run: sudo titia https your.domain.com (it also closes this plain port)."))
    free = shutil.disk_usage(config.DATA_DIR if config.DATA_DIR.exists() else ".").free
    out.append(_c("disk", OK if free > 1024 ** 3 else (WARN if free > 200 * 1024 ** 2 else FAIL), f"{free / 1024 ** 3:.1f} GB free disk",
                  "", "" if free > 1024 ** 3 else "Free some space. Chats, backups and checkpoints grow over time."))
    bad = []
    for p in _dbs():
        try:
            with closing(sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)) as con:
                if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    bad.append(p.name)
        except sqlite3.Error:
            bad.append(p.name)
    out.append(_c("dbs", OK if not bad else FAIL, "Databases are intact" if not bad else "A database is damaged", ", ".join(bad),
                  "" if not bad else "Restore the latest backup under System > Backups."))
    from .models import connections, router
    ents = router.entries()
    if ents:
        out.append(_c("model", OK, f"Model set: {ents[0]['model']}", f"{len(ents) - 1} fallback model(s)"))
        keyless = [c["label"] or c["provider_name"] for c in connections.list_public()
                   if c["enabled"] and c["needs_key"] and not any(not k["invalid"] for k in c["keys"])]
        if keyless:
            out.append(_c("keys", WARN, "A connection has no key", ", ".join(keyless), "Add an API key on the Models page."))
    else:
        out.append(_c("model", WARN, "No model is set up", "TiTia answers with a built-in demo.", "Open Models, add a connection and pick a model."))
    if not (store.get("fallbacks") or []):
        out.append(_c("fallback", WARN, "No fallback model", "If your main model has an outage, TiTia stops answering.", "Add a second model under Models > Fallbacks."))
    v = governance.verify()
    out.append(_c("audit", OK if v["ok"] else FAIL, "Audit log chain is intact" if v["ok"] else "Audit log was changed",
                  f"{v['entries']} entries" + (f"; {v['reason']} (entry {v['broken_at']})" if not v["ok"] else ""),
                  "" if v["ok"] else "Someone edited or removed lines. Keep a copy and investigate who had access."))
    mode = store.get("approvals.mode")
    out.append(_c("approvals", OK if governance.level() != "full" and mode != "off" else WARN,
                  f"Autonomy: {governance.level()}, approvals: {mode}",
                  "" if mode != "off" else "Commands run without asking.", "" if mode != "off" else "Turn approvals back to manual unless this machine is a throwaway."))
    if governance.cap() == 0:
        out.append(_c("budget", WARN, "No monthly token budget", "A runaway loop could spend a lot.", "Set a monthly cap under Governance."))
    for f in ("connections.json", "apikeys.json", "secrets.json", "vault.json", "hooks-secrets.json"):
        p = config.DATA_DIR / f
        if p.exists() and os.name == "posix" and stat.S_IMODE(p.stat().st_mode) & 0o077:
            out.append(_c("perm-" + f, WARN, f"{f} can be read by other users on this machine", "", f"Run: chmod 600 {p}"))
    from . import kanban
    stuck = [t for t in kanban.list_cards(status="running") if t.get("claimed_at") and t["claimed_at"] < time.time() - 2 * kanban.CLAIM_TTL and t["id"] not in kanban._workers]
    if stuck:
        out.append(_c("board", WARN, f"{len(stuck)} board card(s) look stuck", "", "Open the Board and press Run now, or move them."))
    from . import backup
    last = backup.list_all()
    if not last:
        out.append(_c("backup", WARN, "No backup yet", "", "Open System > Backups and create one."))
    elif time.time() - (last[0].get("created") or 0) > 14 * 86400:
        out.append(_c("backup", WARN, "Your last backup is over 2 weeks old", "", "Create a new one."))
    else:
        out.append(_c("backup", OK, "A recent backup exists", last[0]["name"]))
    from .gateway import hub
    if config.TELEGRAM_TOKEN and (store.get("channels.telegram") or {}).get("enabled") and "telegram" not in hub.platforms():
        out.append(_c("chan-telegram", WARN, "Telegram has a token but is not connected", "", "Check the token on the Channels page, and that this server can reach api.telegram.org."))
    worst = FAIL if any(c["status"] == FAIL for c in out) else (WARN if any(c["status"] == WARN for c in out) else OK)
    return {"status": worst, "checks": out, "counts": {s: sum(1 for c in out if c["status"] == s) for s in (OK, WARN, FAIL)}}
