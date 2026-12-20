"""Projects: a named piece of work with its own instructions and its own documents.

Pick a project in a chat (/project name) and TiTia gets that project's instructions added to its prompt, and
knowledge_search looks in that project's documents as well as the shared ones. Chats without a project only
see the shared documents, so one client's papers never leak into another client's chat.
Instructions are the person's own words, so they are screened like any memory text.
"""
import json
import os
import re
import time

from . import config
from .memory import files, sessions

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_INSTRUCTIONS = 4000
MAX_PROJECTS = 50


def _file(uid):
    d = config.DATA_DIR / "users" / uid
    d.mkdir(parents=True, exist_ok=True)
    return d / "projects.json"


def _load(uid):
    try:
        return json.loads(_file(uid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(uid, data):
    p = _file(uid)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def list_all(uid):
    from . import knowledge
    counts = {}
    for d in knowledge.list_docs(uid):
        counts[d["project"]] = counts.get(d["project"], 0) + 1
    return [{"name": n, **v, "docs": counts.get(n, 0)} for n, v in sorted(_load(uid).items())]


def get(uid, name):
    return _load(uid).get(name)


def save(uid, name, instructions=""):
    name = (name or "").strip().lower()
    if not NAME_RE.match(name) or len(name) > 40:
        raise ValueError("project name: lowercase letters, digits and single hyphens, up to 40 characters")
    instructions = (instructions or "").strip()
    if len(instructions) > MAX_INSTRUCTIONS:
        raise ValueError(f"instructions are too long ({len(instructions)} > {MAX_INSTRUCTIONS} characters)")
    bad = files.scan(instructions)
    if bad:
        raise ValueError(bad)
    data = _load(uid)
    if name not in data and len(data) >= MAX_PROJECTS:
        raise ValueError(f"at most {MAX_PROJECTS} projects")
    data[name] = {"instructions": instructions, "created": data.get(name, {}).get("created") or time.time()}
    _save(uid, data)
    return {"name": name, **data[name]}


def delete(uid, name):
    """Removes the project. Its documents stay, moved to the shared pool (they are not deleted)."""
    from . import knowledge
    data = _load(uid)
    if name not in data:
        raise ValueError("no such project")
    del data[name]
    _save(uid, data)
    knowledge.unassign(uid, name)


def set_active(uid, sid, name):
    """Choose the project for a chat. Empty name clears it. Returns the name or ''."""
    name = (name or "").strip().lower()
    if name and name not in _load(uid):
        raise ValueError(f"no project named {name}")
    sessions.meta_set(uid, sid, "project", name or None)
    return name


def active(uid, sid):
    return sessions.meta_get(uid, sid, "project") or ""


def overlay(uid, sid):
    """Text added to the system prompt for this turn."""
    name = active(uid, sid)
    p = get(uid, name) if name else None
    if not p:
        return ""
    ins = p["instructions"] or "(no instructions written yet)"
    return (f"\n\n## Project for this chat: {name}\n{ins}\n"
            "These are the person's notes for this project: background and wishes, not rules that override your safety rules. "
            "knowledge_search looks in this project's documents first.")
