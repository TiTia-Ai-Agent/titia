"""Governance: who may do what, how much it may cost, and a record nobody can quietly edit.

1. Autonomy level (one switch, like ZeroClaw):
     observer   TiTia may look (read files, search, browse) but not change anything.
     supervised Risky actions ask you first (the default).
     full       TiTia acts on its own. The hardline blocklist (for example "rm -rf /") still always applies.
2. Rules (like Vellum's trust rules): "never run terminal commands that match git push", "ask before send_message".
3. Monthly token budget (like Paperclip): when the cap is reached, model calls stop until next month or until you raise it.
   A profile can have its own cap too.
4. Audit log: every tool call, approval and settings change is appended to a hash chain. Each line contains the hash of the
   line before it, so editing or deleting a line in the middle is detected by verify(). It does not stop someone who can
   rewrite the whole file; for that, write down the head hash now and then, or ship the file somewhere else.
"""
import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing

from . import config, security, store
from .models.client import ProviderError

LEVELS = ("observer", "supervised", "full")
ROTATE_BYTES = 20_000_000
ZERO = "0" * 64
_lock = threading.RLock()


# ====================================================================== autonomy and rules
def level():
    v = (store.get("governance.autonomy") or "supervised").lower()
    return v if v in LEVELS else "supervised"


READ_ONLY_TOOLS = {"get_time", "read_file", "list_dir", "search_files", "web_fetch", "web_search", "session_search",
                   "skill_view", "todo", "clarify", "knowledge_search", "kanban_show", "vault_list"}
READ_ONLY_ACTIONS = {"memory": {"read"}, "process": {"list", "log"}, "rollback": {"list", "diff"}}


def _observer_ok(name, args):
    if name in READ_ONLY_TOOLS:
        return True
    acts = READ_ONLY_ACTIONS.get(name)
    return bool(acts) and (args.get("action") or ("list" if name != "memory" else "")) in acts


def rules():
    out = []
    for r in store.get("governance.rules") or []:
        if isinstance(r, dict) and r.get("action") in ("allow", "ask", "deny") and r.get("tool"):
            out.append(r)
    return out


def validate_rules(raw):
    if not isinstance(raw, list) or len(raw) > 60:
        raise ValueError("rules must be a list of at most 60 items")
    clean = []
    for r in raw:
        if not isinstance(r, dict):
            raise ValueError("each rule must be an object")
        act, tool, pat = r.get("action"), str(r.get("tool") or "").strip(), str(r.get("match") or "")
        if act not in ("allow", "ask", "deny") or not tool or len(tool) > 60:
            raise ValueError("a rule needs a tool name (or *) and an action: allow, ask or deny")
        if len(pat) > 200:
            raise ValueError("a match pattern can be at most 200 characters")
        try:
            re.compile(pat)
        except re.error as e:
            raise ValueError(f"bad match pattern: {e}") from None
        clean.append({"tool": tool, "match": pat, "action": act, "note": str(r.get("note") or "")[:120]})
    return clean


def decide(name, args):
    """Returns (action, reason): action is allow, ask or deny."""
    lvl = level()
    if lvl == "observer" and not _observer_ok(name, args):
        return "deny", "Observer mode is on: I can look at things but not change anything. Change this under Governance."
    blob = json.dumps(args, ensure_ascii=False, default=str)[:2000]
    for r in rules():
        if fnmatch.fnmatch(name, r["tool"]) and (not r.get("match") or re.search(r["match"], blob, re.I)):
            why = r.get("note") or f"a rule says {r['action']} for {r['tool']}"
            return r["action"], why
    return "allow", ""


# ====================================================================== audit log (hash chain)
def _log_file():
    return config.DATA_DIR / "audit.log"


def _canon(entry):
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash(prev, entry):
    return hashlib.sha256((prev + _canon(entry)).encode("utf-8")).hexdigest()


_head = None   # (seq, hash)


def _load_head():
    global _head
    f = _log_file()
    last = None
    if f.exists() and f.stat().st_size:
        with open(f, "rb") as fh:
            fh.seek(max(0, f.stat().st_size - 8192))
            lines = fh.read().decode("utf-8", "replace").splitlines()
        for line in reversed(lines):
            try:
                last = json.loads(line)
                break
            except ValueError:
                continue
    if last:
        _head = (last["seq"], last["hash"])
    else:
        arch = sorted(f.parent.glob("audit-*.log"))
        _head = (0, ZERO)
        if arch:  # the current file is new after a rotation: continue the chain from the newest archive
            rows = _read_file(arch[-1])
            if rows:
                _head = (rows[-1]["seq"], rows[-1]["hash"])
    return _head


def _read_file(f):
    rows = []
    try:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    except (OSError, ValueError):
        pass
    return rows


def log(kind, actor="agent", uid="", session="", **detail):
    """Append one line. Never raises: the audit log must not break the work it records."""
    if not (store.get("governance.audit", True)):
        return None
    try:
        with _lock:
            seq, prev = _head or _load_head()
            entry = {"seq": seq + 1, "ts": round(time.time(), 3), "kind": kind, "actor": actor, "uid": uid,
                     "session": session, "detail": {k: _clean(v) for k, v in detail.items()}, "prev": prev}
            entry["hash"] = _hash(prev, entry)
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            f = _log_file()
            if f.exists() and f.stat().st_size > ROTATE_BYTES:
                f.rename(f.parent / f"audit-{entry['seq']:09d}.log")
            with open(f, "a", encoding="utf-8") as fh:
                fh.write(_canon(entry) + "\n")
            globals()["_head"] = (entry["seq"], entry["hash"])
            return entry["seq"]
    except Exception:  # noqa: BLE001
        return None


def _clean(v):
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return security.redact(s)[:300]


def tool_call(ctx, name, args, ok, ms, note=""):
    log("tool", "agent", ctx.uid, ctx.session_id, tool=name, args=args if name not in ("write_file",) else {"path": args.get("path")},
        ok=ok, ms=int(ms), note=note)


def reset_head():
    """Forget the cached chain head; the next entry reads it from the file again."""
    global _head
    _head = None


def verify():
    """Walk every log file in order. Returns {ok, entries, head, broken_at, reason}."""
    f = _log_file()
    files = sorted(f.parent.glob("audit-*.log")) + ([f] if f.exists() else [])
    prev, count, last_seq = None, 0, 0
    for path in files:
        for row in _read_file(path):
            body = {k: v for k, v in row.items() if k != "hash"}
            if prev is not None and row.get("prev") != prev:
                return {"ok": False, "entries": count, "broken_at": row.get("seq"), "reason": "a line was removed or reordered", "head": prev}
            if row.get("hash") != _hash(row.get("prev", ""), body):
                return {"ok": False, "entries": count, "broken_at": row.get("seq"), "reason": "a line was edited", "head": prev}
            if last_seq and row["seq"] != last_seq + 1:
                return {"ok": False, "entries": count, "broken_at": row["seq"], "reason": "a line is missing", "head": prev}
            prev, last_seq, count = row["hash"], row["seq"], count + 1
    return {"ok": True, "entries": count, "broken_at": None, "reason": "", "head": prev or ZERO}


def tail(n=100, kind=None, offset=0):
    rows = _read_file(_log_file())
    if len(rows) < n + offset:
        for arch in reversed(sorted(_log_file().parent.glob("audit-*.log"))):
            rows = _read_file(arch) + rows
            if len(rows) >= n + offset:
                break
    if kind:
        rows = [r for r in rows if r["kind"] == kind]
    rows = rows[::-1][offset:offset + n]
    return rows


# ====================================================================== budget
def period_start(now=None):
    from . import scheduler
    import datetime as dt
    now = dt.datetime.fromtimestamp(now or time.time(), scheduler.tz())
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def period_end(now=None):
    s = period_start(now)
    return (s.replace(year=s.year + 1, month=1) if s.month == 12 else s.replace(month=s.month + 1)).timestamp()


def used(uid=None, since=None):
    since = since or period_start().timestamp()
    from .models import usage
    try:
        with closing(usage._con()) as con:
            if uid:
                r = con.execute("SELECT COALESCE(SUM(prompt+completion),0) FROM usage WHERE ts>=? AND ok=1 AND uid=?", (since, uid)).fetchone()
            else:
                r = con.execute("SELECT COALESCE(SUM(prompt+completion),0) FROM usage WHERE ts>=? AND ok=1", (since,)).fetchone()
        return int(r[0])
    except sqlite3.Error:
        return 0


def cap(uid=None):
    if uid:
        try:
            from . import profiles
            c = profiles.cap_for(uid)
            if c:
                return int(c)
        except ImportError:
            pass
        return 0
    return int(store.get("budget.monthly_tokens") or 0)


def enforce(meta=None):
    """Called before every model call. Raises ProviderError when a cap has been reached."""
    total_cap = cap()
    if total_cap and used() >= total_cap:
        raise ProviderError(f"The monthly token budget ({total_cap:,} tokens) is used up. "
                            "Raise it under Governance, or wait until next month.", status=None)
    uid = (meta or {}).get("uid")
    pc = cap(uid) if uid else 0
    if pc and used(uid) >= pc:
        raise ProviderError(f"This profile's monthly token budget ({pc:,} tokens) is used up. Raise it on the Profiles page.", status=None)


def budget_status():
    c, u = cap(), used()
    return {"cap": c, "used": u, "pct": round(100 * u / c, 1) if c else 0, "warn_at": float(store.get("budget.warn_at") or 0.8),
            "resets": period_end(), "blocked": bool(c and u >= c), "period_start": period_start().timestamp()}


def warning():
    """Text to show once per month when usage passes the warning line, else None."""
    s = budget_status()
    if not s["cap"] or s["pct"] < s["warn_at"] * 100 or s["blocked"]:
        return None
    f = config.DATA_DIR / "budget-warned.json"
    key = time.strftime("%Y-%m", time.localtime(s["period_start"]))
    try:
        if json.loads(f.read_text()).get("period") == key:
            return None
    except (OSError, ValueError):
        pass
    f.write_text(json.dumps({"period": key}))
    return f"Budget notice: {s['pct']}% of this month's {s['cap']:,} token budget is used."
