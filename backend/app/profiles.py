"""Profiles: more than one agent, each with its own identity, memory, skills and files.

A profile is a named agent ("Researcher", "Writer"). It has a role, a personality (its SOUL.md), a set of tools it may use,
optionally its own model and its own monthly token budget, and a boss (reports_to) so you can see an org chart.
Everything a profile remembers lives in its own folder (users/p-<name>/), apart from yours.
You can chat with a profile, hand it a task from another chat (ask_profile), or give it cards on the board (kanban.py).
"""
import json
import os
import re
import shutil
import threading
import time

from . import config, store
from .memory import files

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")
_lock = threading.RLock()
SAFE_DEFAULT = ["web", "file", "memory", "skills", "history", "todo", "code"]

TEMPLATES = {
    "researcher": {"title": "Researcher", "color": "#4aa3a0", "toolsets": ["web", "file", "memory", "skills", "history", "todo"],
                   "soul": "You are a careful researcher. You find sources, compare them, and say plainly what is certain and what is not. "
                           "You always list the sources you used and you never present a guess as a fact."},
    "writer": {"title": "Writer", "color": "#d98aa1", "toolsets": ["file", "memory", "skills", "history", "todo"],
               "soul": "You are a clear, warm writer. You turn rough notes into finished text that fits the reader. "
                       "You ask what the text is for before you start, and you keep sentences short."},
    "coder": {"title": "Coder", "color": "#8ab4f2", "toolsets": ["file", "terminal", "code", "memory", "skills", "history", "todo"],
              "soul": "You are a pragmatic software engineer. You read before you change, make the smallest change that works, "
                      "run it to check, and explain what you did in a few lines."},
    "planner": {"title": "Planner", "color": "#f2b632", "toolsets": ["file", "memory", "skills", "history", "todo", "delegation"],
                "soul": "You are a planner. You break a goal into small steps, say who should do each one, and note what each step needs first."},
    "reviewer": {"title": "Reviewer", "color": "#f08a4b", "toolsets": ["file", "web", "memory", "history", "todo"],
                 "soul": "You are a strict but fair reviewer. You check work against what was asked, list real problems first, "
                         "and say clearly when something is good enough to ship."},
}


def _file():
    return config.DATA_DIR / "profiles.json"


def _load():
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(rows):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, _file())


def uid_of(name):
    return "p-" + name


def is_profile_uid(uid):
    return str(uid).startswith("p-")


def list_all():
    return _load()


def get(name):
    for p in _load():
        if p["name"] == name:
            return p
    return None


def by_uid(uid):
    return get(uid[2:]) if is_profile_uid(uid) else None


def cap_for(uid):
    p = by_uid(uid)
    return int(p.get("monthly_tokens") or 0) if p else 0


def toolsets_for(name):
    p = get(name)
    return list(p["toolsets"]) if p else None


def _clean(fields, existing=None):
    from . import tools
    out = dict(existing or {})
    known = set(tools.toolset_map()) | {"web", "file", "terminal", "code", "memory", "skills", "history", "todo", "clarify", "delegation", "cron", "messaging", "mcp"}
    if "title" in fields:
        out["title"] = str(fields["title"] or "")[:60]
    if "role" in fields:
        out["role"] = str(fields["role"] or "")[:300]
    if "color" in fields:
        c = str(fields["color"] or "")
        if c and not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
            raise ValueError("color looks like #4aa3a0")
        out["color"] = c
    if "toolsets" in fields:
        ts = [t for t in fields["toolsets"] or []]
        if not set(ts) <= known:
            raise ValueError("unknown toolset: " + ", ".join(sorted(set(ts) - known)))
        out["toolsets"] = ts
    if "monthly_tokens" in fields:
        n = int(fields["monthly_tokens"] or 0)
        if not 0 <= n <= 10**12:
            raise ValueError("monthly_tokens must be 0 (no cap) or a positive number")
        out["monthly_tokens"] = n
    if "model" in fields:
        m = fields["model"] or {}
        if m and not (m.get("connection") and m.get("model")):
            raise ValueError("a model needs a connection and a model name")
        out["model"] = {"connection": m.get("connection"), "model": m.get("model")} if m else {}
    if "reports_to" in fields:
        boss = fields["reports_to"] or ""
        if boss and not get(boss):
            raise ValueError("the boss must be an existing profile")
        out["reports_to"] = boss
    return out


def create(name, template=None, soul=None, **fields):
    name = (name or "").strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("name: lowercase letters, digits and -, up to 24 characters")
    with _lock:
        if get(name):
            raise ValueError("a profile with that name exists")
        t = TEMPLATES.get(template or "", {})
        base = {"name": name, "title": t.get("title", name.title()), "role": "", "color": t.get("color", "#8ad39c"),
                "toolsets": t.get("toolsets", SAFE_DEFAULT), "monthly_tokens": 0, "model": {}, "reports_to": "",
                "created": time.time()}
        row = _clean({k: v for k, v in fields.items() if v is not None}, base)
        uid = uid_of(name)
        files.user_dir(uid)
        text = (soul or t.get("soul") or f"You are {row['title']}. {row['role']}".strip())
        files.write(uid, "SOUL.md", text)
        _save(_load() + [row])
    return row


def update(name, soul=None, **fields):
    with _lock:
        rows = _load()
        for i, r in enumerate(rows):
            if r["name"] == name:
                if fields.get("reports_to") == name:
                    raise ValueError("a profile cannot report to itself")
                if fields.get("reports_to") and _is_below(rows, fields["reports_to"], name):
                    raise ValueError("that would make a loop in the org chart")
                rows[i] = _clean(fields, r)
                if soul is not None:
                    files.write(uid_of(name), "SOUL.md", soul)
                _save(rows)
                return rows[i]
    raise ValueError("no such profile")


def _is_below(rows, who, ancestor):
    """True if `who` already reports (directly or not) to `ancestor`."""
    seen, cur = set(), who
    by = {r["name"]: r for r in rows}
    while cur and cur not in seen:
        if cur == ancestor:
            return True
        seen.add(cur)
        cur = (by.get(cur) or {}).get("reports_to")
    return False


def delete(name):
    with _lock:
        rows = _load()
        if name not in {r["name"] for r in rows}:
            raise ValueError("no such profile")
        for r in rows:
            if r.get("reports_to") == name:
                r["reports_to"] = ""
        _save([r for r in rows if r["name"] != name])
        src = config.DATA_DIR / "users" / uid_of(name)
        if src.exists():
            trash = config.DATA_DIR / "profiles-trash"
            trash.mkdir(exist_ok=True)
            shutil.move(str(src), str(trash / f"{name}-{time.time_ns()}"))
        from .memory import sessions
        sessions.forget(uid_of(name))


def soul(name):
    return files.read(uid_of(name), "SOUL.md")


def org_chart():
    rows = _load()
    kids = {}
    for r in rows:
        kids.setdefault(r.get("reports_to") or "", []).append(r)

    def build(r):
        return {**r, "reports": [build(c) for c in kids.get(r["name"], [])]}
    return {"you": [build(r) for r in kids.get("", [])]}


def usage_summary():
    from . import governance
    return {r["name"]: {"used": governance.used(uid_of(r["name"])), "cap": int(r.get("monthly_tokens") or 0)} for r in _load()}


def provider_override(uid):
    """A Router with just this profile's model, or None to use the normal one."""
    p = by_uid(uid)
    if p and (p.get("model") or {}).get("connection"):
        from .models import router
        m = p["model"]
        base = next((e for e in router.entries() if e["connection"] == m["connection"] and e["model"] == m["model"]), None)
        return router.Router([base or {"connection": m["connection"], "model": m["model"], "context_length": 0, "max_tokens": 4096}])
    return None
