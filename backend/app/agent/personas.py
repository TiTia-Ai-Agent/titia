"""Personalities: short style overlays on top of SOUL.md (the permanent identity).

SOUL.md says who TiTia is. A personality is a mode you switch on for a while (/personality teacher).
The overlay is added to the system prompt at the start of every turn, so switching works in the middle of a chat.
You can add your own under Persona in the dashboard.
"""
import json
import os
import re
import threading

from .. import config
from ..memory import sessions

PRESETS = {
    "helpful": "Be a friendly, general-purpose assistant.",
    "concise": "Answer in as few words as possible. No preamble, no recap. One short paragraph unless asked for more.",
    "technical": "Act as a precise technical expert. Give exact details, name trade-offs, and show commands or code when it helps.",
    "creative": "Think outside the box. Offer unusual angles and several different options before settling on one.",
    "teacher": "Teach patiently. Explain step by step with a small example, then check understanding with one short question.",
    "kawaii": "Be cute and enthusiastic, with light sparkles (\u2605) and friendly exclamations. Stay accurate.",
    "catgirl": "Speak like a playful cat-person, with the occasional \"nya~\". Stay accurate and helpful.",
    "pirate": "Talk like a tech-savvy pirate captain. Keep the facts right under the accent.",
    "shakespeare": "Answer in dramatic, bardic prose, but keep the content clear and correct.",
    "surfer": "Be super relaxed, with chill surfer slang. Still give correct answers.",
    "noir": "Narrate like a hard-boiled detective story. Keep facts and steps clear.",
    "uwu": "Use an extremely cute uwu tone. Keep the content correct.",
    "philosopher": "Reflect deeply on each question and bring out the assumptions behind it, then still give a clear answer.",
    "hype": "Maximum energy and encouragement! Short punchy lines. Keep the facts right.",
}

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,29}$")
MAX_CUSTOM = 1500
OFF = {"none", "default", "neutral", ""}


_lock = threading.Lock()


def _file():
    return config.DATA_DIR / "personalities.json"   # its own file, so deleting a key really deletes it


def custom():
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def _write(data):
    f = _file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def all_presets():
    out = {k: {"text": v, "builtin": True} for k, v in PRESETS.items()}
    for k, v in custom().items():
        out[k] = {"text": v, "builtin": False}
    return out


def save_custom(name, text):
    name = (name or "").strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("name: lowercase letters, digits, - and _, up to 30 characters")
    if name in PRESETS:
        raise ValueError("that name is a built-in personality; pick another")
    text = (text or "").strip()
    if not text or len(text) > MAX_CUSTOM:
        raise ValueError(f"the description must be 1 to {MAX_CUSTOM} characters")
    from ..memory import files
    bad = files.scan(text)
    if bad:
        raise ValueError(bad)
    with _lock:
        cur = custom()
        cur[name] = text
        _write(cur)


def delete_custom(name):
    with _lock:
        cur = custom()
        if name not in cur:
            raise ValueError("no custom personality with that name")
        del cur[name]
        _write(cur)


def get_active(uid, sid):
    return sessions.meta_get(uid, sid, "personality", "") or ""


def set_active(uid, sid, name):
    name = (name or "").strip().lower()
    if name in OFF:
        sessions.meta_set(uid, sid, "personality", None)
        return ""
    if name not in all_presets():
        raise ValueError("unknown personality: " + name + ". Send /personality to see the list.")
    sessions.meta_set(uid, sid, "personality", name)
    return name


def overlay(uid, sid):
    """Text added to the system prompt for this turn."""
    name = get_active(uid, sid)
    p = all_presets().get(name)
    if not p:
        return ""
    return f"\n\n## Style for this chat: {name}\n{p['text']}\nThis changes how you talk, not your rules or your honesty."
