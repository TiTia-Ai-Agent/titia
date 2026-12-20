"""Ask the person before a risky action (Hermes-style). The agent thread blocks until they answer.

Modes: manual (ask), off (run everything except the hardline blocklist). Cron runs have no one to ask,
so they use cron_mode: deny (default) or approve.
The hardline blocklist can never be overridden by any setting.
"""
import fnmatch
import threading
import time
import uuid

from . import security, store

_pending = {}
_lock = threading.Lock()


def _id():
    return "ap_" + uuid.uuid4().hex[:10]


def list_pending():
    with _lock:
        return [{"id": k, "kind": v["kind"], "detail": v["detail"], "reason": v["reason"], "age": int(time.time() - v["ts"]),
                 "session_id": v["session_id"]} for k, v in _pending.items() if v["decision"] is None]


def resolve(aid, approve, remember=False):
    with _lock:
        p = _pending.get(aid)
        if not p or p["decision"] is not None:
            return False
        p["decision"] = bool(approve)
        p["remember"] = bool(remember and approve)
        p["event"].set()
    return True


def _allowlisted(cmd):
    return any(fnmatch.fnmatch(cmd.strip(), pat) for pat in store.get("command_allowlist") or [])


def ask(ctx, kind, detail, reason):
    """Returns (allowed, message). Blocks until answered, or the timeout (which means no)."""
    from . import governance
    mode = "off" if governance.level() == "full" else store.get("approvals.mode")
    if ctx.cron:
        ok = store.get("approvals.cron_mode") == "approve"
        return ok, "" if ok else "this is a scheduled run, and nobody is there to approve it"
    if mode == "off":
        return True, ""
    aid = _id()
    p = {"kind": kind, "detail": security.redact(detail)[:600], "reason": reason, "ts": time.time(),
         "event": threading.Event(), "decision": None, "remember": False, "session_id": ctx.session_id}
    with _lock:
        _pending[aid] = p
    ctx.emit("approval", {"id": aid, "kind": kind, "detail": p["detail"], "reason": reason})
    timeout = float(store.get("approvals.timeout") or 120)
    end = time.time() + timeout
    while not p["event"].wait(0.25):
        if ctx.abort.is_set() or time.time() > end:
            break
    with _lock:
        _pending.pop(aid, None)
    if p["decision"] is True:
        if p["remember"] and kind == "command":
            al = list(store.get("command_allowlist") or [])
            if detail.strip() not in al:
                store.update({"command_allowlist": al + [detail.strip()]})
        return True, ""
    ctx.emit("approval_done", {"id": aid, "approved": False})
    return False, "the person said no" if p["decision"] is False else "no answer in time, so I did not run it"


def check_command(ctx, cmd):
    verdict, why = security.command_verdict(cmd)
    if verdict == "block":
        return False, f"blocked for safety ({why}). No setting can allow this."
    if verdict == "ok" or _allowlisted(cmd):
        return True, ""
    return ask(ctx, "command", cmd, why)


def check_code(ctx, code):
    verdict, why = security.code_verdict(code)
    if verdict == "ok":
        return True, ""
    return ask(ctx, "code", code[:500], why)
