"""The heartbeat: TiTia wakes up on its own, reads your checklist (HEARTBEAT.md), and speaks only if something needs you.

Write the checklist in plain words in HEARTBEAT.md ("check that mysite.com loads", "tell me if a card on the board is blocked").
Every N minutes, inside the hours you choose, TiTia reads it, does the checks with its tools, and answers HEARTBEAT_OK when all is well.
That quiet answer is thrown away. Anything else is sent to your chat (deliver_to) and kept in Activity.
Cost: each beat is one short model run, so set the interval to what you really need. Turned off by default.
"""
import datetime
import re
import threading

from . import config, governance, hooks, store
from .memory import sessions

OK = "HEARTBEAT_OK"
FILE = "HEARTBEAT.md"
TEMPLATE = ("# Heartbeat checklist\n"
            "# Write what TiTia should look at every time it wakes up. Lines starting with # are ignored.\n"
            "# Examples:\n"
            "# - Check that https://example.com answers.\n"
            "# - If a card on the board is blocked, tell me which one and why.\n")
_running = threading.Lock()


def _path():
    p = config.DATA_DIR / "users" / config.OWNER / "workspace"
    p.mkdir(parents=True, exist_ok=True)
    return p / FILE


def read_file():
    p = _path()
    return p.read_text(encoding="utf-8") if p.exists() else TEMPLATE


def write_file(text):
    if len(text) > 8000:
        raise ValueError("the checklist is too long (8000 characters at most)")
    from .memory import files
    bad = files.scan(text)
    if bad:
        raise ValueError(bad)
    _path().write_text(text, encoding="utf-8")


def checklist(text=None):
    text = read_file() if text is None else text
    items = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    return [i[2:].strip() if i.startswith(("- ", "* ")) else i for i in items]


def _hm(s):
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(s or ""))
    if not m:
        raise ValueError("times look like 08:00")
    return int(m[1]) * 60 + int(m[2])


def validate(cfg):
    if "every_minutes" in cfg and not 5 <= int(cfg["every_minutes"]) <= 1440:
        raise ValueError("every_minutes must be between 5 and 1440")
    for k in ("active_from", "active_to"):
        if k in cfg:
            _hm(cfg[k])


def in_hours(cfg, now=None):
    now = now or datetime.datetime.now()
    a, b = _hm(cfg.get("active_from", "08:00")), _hm(cfg.get("active_to", "22:00"))
    cur = now.hour * 60 + now.minute
    if a == b:
        return True
    return a <= cur < b if a < b else (cur >= a or cur < b)      # an overnight window like 22:00-06:00 works too


def due(cfg, now_ts, now=None):
    return bool(cfg.get("enabled")) and in_hours(cfg, now) and now_ts - float(cfg.get("last_run") or 0) >= int(cfg.get("every_minutes", 30)) * 60


def _prompt(items):
    return ("This is your scheduled heartbeat. Nobody is typing to you. Go through this checklist with your tools:\n\n" +
            "\n".join("- " + i for i in items) +
            f"\n\nIf everything is fine and nothing needs the person, answer with exactly {OK} and nothing else. "
            "If something needs them, write a short message (a few lines, plain words) saying what and why. Do not ask questions; nobody can answer now.")


def beat(force=False):
    """Run one heartbeat. Returns {"ran": bool, "quiet": bool, "text": str, "reason": str}."""
    cfg = store.get("heartbeat") or {}
    items = checklist()
    if not items:
        return {"ran": False, "reason": "The checklist is empty. Write something in HEARTBEAT.md."}
    if not _running.acquire(blocking=False):
        return {"ran": False, "reason": "A heartbeat is already running."}
    try:
        from .agent import llm, loop
        if llm.get_provider().name == "demo":
            return {"ran": False, "reason": "No model is set up yet."}
        try:
            governance.enforce({"uid": config.OWNER})
        except Exception as e:  # noqa: BLE001  (a spent budget is a reason to stay quiet, not to crash)
            return {"ran": False, "reason": str(e)}
        sid = loop.new_session(config.OWNER, "heartbeat")
        text = (loop.run_conversation(config.OWNER, sid, _prompt(items), "heartbeat", cron=True, max_steps=20) or "").strip()
        quiet = text.upper().startswith(OK) and len(text) < len(OK) + 40
        result = "ok" if quiet else "message"
        store.update({"heartbeat": {"last_run": __import__("time").time(), "last_result": result, "last_text": "" if quiet else text[:1500]}})
        if quiet:
            sessions.delete(config.OWNER, sid)
        else:
            _deliver(cfg.get("deliver_to"), text)
            hooks.emit("heartbeat:alert", config.OWNER, sid, text=text[:500])
        governance.log("heartbeat", actor="heartbeat", result=result)
        return {"ran": True, "quiet": quiet, "text": "" if quiet else text, "session": None if quiet else sid}
    finally:
        _running.release()


def _deliver(target, text):
    if not target:
        return
    try:
        from .gateway import hub
        hub.send(target, "Heartbeat: " + text[:3500])
    except Exception:  # noqa: BLE001
        pass


def maybe_beat():
    """Called every scheduler tick."""
    import time
    cfg = store.get("heartbeat") or {}
    if due(cfg, time.time()):
        store.update({"heartbeat": {"last_run": time.time()}})     # move the clock first so a slow beat is never doubled
        threading.Thread(target=beat, daemon=True).start()
