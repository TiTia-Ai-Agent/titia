"""DM pairing (Hermes-style). A stranger who messages the bot gets a one-time code; the owner approves it
in the dashboard. No code means no access.

Rules: 8-character codes from an alphabet without look-alike letters, valid 1 hour, one request per person per
10 minutes, at most 3 waiting codes per channel, and 5 wrong approvals lock approving for an hour.
"""
import json
import secrets
import threading
import time

from .. import config, store

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
TTL, REQ_GAP, MAX_PENDING, MAX_FAILS, LOCK = 3600, 600, 3, 5, 3600
_lock = threading.Lock()


def _file():
    return config.DATA_DIR / "pairing.json"


def _load():
    try:
        d = json.loads(_file().read_text(encoding="utf-8")) if _file().exists() else {}
    except (OSError, ValueError):
        d = {}
    for k in ("pending", "approved", "last_request", "fails"):
        d.setdefault(k, {})
    return d


def _save(d):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(_file())


def configured_allowed(platform, extra=()):
    """People always allowed: the settings list, the environment variable, and the constructor argument."""
    out = {str(x) for x in (store.get(f"channels.{platform}.allowed") or [])} | {str(x) for x in extra}
    if platform == "telegram":
        out |= config.TELEGRAM_ALLOWED
    return out


def is_allowed(platform, user, extra=()):
    user = str(user)
    if user in configured_allowed(platform, extra):
        return True
    with _lock:
        return user in _load()["approved"].get(platform, {})


def request(platform, user, name=""):
    """Returns ("code", CODE) | ("wait", seconds) | ("full", None) | ("ok", None) when already approved."""
    user, now = str(user), time.time()
    with _lock:
        d = _load()
        if user in d["approved"].get(platform, {}):
            return "ok", None
        pend = {c: v for c, v in d["pending"].get(platform, {}).items() if now - v["ts"] < TTL}
        d["pending"][platform] = pend
        for c, v in pend.items():  # same person asks again: remind them of the same code
            if v["user"] == user:
                _save(d)
                return "code", c
        last = d["last_request"].setdefault(platform, {}).get(user, 0)
        if now - last < REQ_GAP:
            return "wait", int(REQ_GAP - (now - last))
        if len(pend) >= MAX_PENDING:
            return "full", None
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        pend[code] = {"user": user, "name": name[:60], "ts": now}
        d["last_request"][platform][user] = now
        _save(d)
        return "code", code


def approve(platform, code):
    """Returns the approved user id, or raises ValueError."""
    code, now = (code or "").strip().upper(), time.time()
    with _lock:
        d = _load()
        f = d["fails"].setdefault(platform, {"n": 0, "until": 0})
        if f["until"] > now:
            raise ValueError(f"too many wrong codes; approving is locked for {int((f['until'] - now) // 60) + 1} more minutes")
        v = d["pending"].get(platform, {}).get(code)
        if not v or now - v["ts"] >= TTL:
            f["n"] += 1
            if f["n"] >= MAX_FAILS:
                f.update(n=0, until=now + LOCK)
            _save(d)
            raise ValueError("that code is not valid (or it expired)")
        del d["pending"][platform][code]
        d["approved"].setdefault(platform, {})[v["user"]] = {"name": v["name"], "ts": now}
        f["n"] = 0
        _save(d)
        return v["user"]


def revoke(platform, user):
    with _lock:
        d = _load()
        ok = d["approved"].get(platform, {}).pop(str(user), None) is not None
        _save(d)
        return ok


def deny(platform, code):
    with _lock:
        d = _load()
        ok = d["pending"].get(platform, {}).pop((code or "").strip().upper(), None) is not None
        _save(d)
        return ok


def overview():
    now = time.time()
    with _lock:
        d = _load()
    return {"pending": [{"platform": p, "code": c, "user": v["user"], "name": v["name"], "minutes_left": int((TTL - (now - v["ts"])) // 60)}
                        for p, items in d["pending"].items() for c, v in items.items() if now - v["ts"] < TTL],
            "approved": [{"platform": p, "user": u, "name": v["name"]} for p, items in d["approved"].items() for u, v in items.items()]}
