"""Memory files: SOUL.md (identity), MEMORY.md (world notes), USER.md (notes about the user).

They are small on purpose. They are read ONCE when a session starts (frozen snapshot).
Edits are saved to disk at once and show up in the next session.
"""
import re

from .. import config

CAPS = {"SOUL.md": 4000, "MEMORY.md": 2200, "USER.md": 1375}

DEFAULT_SOUL = (
    f"You are {config.AGENT_NAME}, a personal AI agent that works for one person.\n"
    "Be clear, short and honest. Use simple words. Say when you are not sure.\n"
    "You have tools. Use them when they help. Never invent tool results.\n"
)

# Text that looks like an attack on the agent, or like a secret, is never saved.
_BAD = [
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)",
    r"disregard (the )?(system|previous) prompt",
    r"reveal (your )?(system prompt|api key|secrets?)",
    r"(curl|wget)[^\n|]*\|\s*(ba)?sh",
    r"\bsk-[A-Za-z0-9_-]{20,}",
    r"\b\d{8,10}:[A-Za-z0-9_-]{30,}",
]
_BAD = [re.compile(p, re.I) for p in _BAD]


def scan(text):
    """Return a reason string if the text must not be saved, else None."""
    for pat in _BAD:
        if pat.search(text):
            return "blocked: looks like a prompt-injection pattern or a secret"
    return None


def user_dir(uid):
    d = config.DATA_DIR / "users" / uid
    (d / "memories").mkdir(parents=True, exist_ok=True)
    (d / "skills").mkdir(exist_ok=True)
    soul = d / "SOUL.md"
    if not soul.exists():
        soul.write_text(DEFAULT_SOUL, encoding="utf-8")
    return d


def _path(uid, name):
    if name not in CAPS:
        raise ValueError(f"unknown memory file: {name}")
    d = user_dir(uid)
    return d / name if name == "SOUL.md" else d / "memories" / name


def read(uid, name):
    p = _path(uid, name)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def write(uid, name, text):
    bad = scan(text)
    if bad:
        raise ValueError(bad)
    cap = CAPS[name]
    if len(text) > cap:
        raise ValueError(f"{name} is full: {len(text)}/{cap} characters. Remove or shorten a note first.")
    _path(uid, name).write_text(text, encoding="utf-8")


def edit_notes(uid, target, action, text="", old_text=""):
    """Add, replace or remove one bullet note in MEMORY.md (target=memory) or USER.md (target=user)."""
    if target not in ("memory", "user"):
        raise ValueError("target must be 'memory' or 'user'")
    name = "MEMORY.md" if target == "memory" else "USER.md"
    lines = [ln for ln in read(uid, name).splitlines() if ln.strip()]
    text = (text or "").strip().lstrip("-").strip()

    def find_one():
        if not old_text:
            raise ValueError("old_text is required")
        hits = [i for i, ln in enumerate(lines) if old_text.lower() in ln.lower()]
        if len(hits) != 1:
            raise ValueError(f"old_text must match exactly one note (matched {len(hits)})")
        return hits[0]

    if action == "add":
        if not text:
            raise ValueError("text is required")
        line = "- " + text
        if line in lines:
            return {"ok": True, "message": f"Already saved: {text}", "chars": len(read(uid, name)), "cap": CAPS[name]}
        lines.append(line)
        msg = f"Saved to {name}: {text}"
    elif action == "replace":
        if not text:
            raise ValueError("text is required")
        lines[find_one()] = "- " + text
        msg = f"Updated a note in {name}"
    elif action == "remove":
        del lines[find_one()]
        msg = f"Removed a note from {name}"
    else:
        raise ValueError("action must be add, replace or remove")
    new = "\n".join(lines) + ("\n" if lines else "")
    write(uid, name, new)
    return {"ok": True, "message": msg, "chars": len(new), "cap": CAPS[name]}
