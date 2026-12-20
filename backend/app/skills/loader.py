"""Skills: one folder per skill with a SKILL.md (agentskills.io format: name + description + Markdown)."""
import difflib
import json
import pathlib
import re
import shutil
import time

from ..memory import files

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_BODY = 20000  # about 5,000 tokens
_DANGER = [re.compile(p, re.I) for p in [
    r"(curl|wget)[^\n|]*\|\s*(ba)?sh",
    r"rm\s+-rf\s+/(\s|$)",
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)",
    r"\bsk-[A-Za-z0-9_-]{20,}",
]]


def _root(uid):
    return files.user_dir(uid) / "skills"


def parse(text):
    """Split a SKILL.md into (frontmatter dict, body)."""
    if not text.startswith("---"):
        raise ValueError("SKILL.md must start with a --- frontmatter block")
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("frontmatter is not closed with ---")
    meta = {}
    for line in text[3:end].strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, text[end + 4:].lstrip("\n")


def validate(name, content):
    if not NAME_RE.match(name or "") or len(name) > 64:
        raise ValueError("skill name: lowercase letters, digits and single hyphens, max 64 characters")
    meta, body = parse(content)
    if meta.get("name") != name:
        raise ValueError("frontmatter name must equal the skill name")
    desc = meta.get("description", "")
    if not (1 <= len(desc) <= 1024):
        raise ValueError("description must be 1 to 1024 characters")
    if len(content) > MAX_BODY:
        raise ValueError(f"skill is too long ({len(content)} > {MAX_BODY} characters)")
    if not body.strip():
        raise ValueError("skill body is empty")
    for pat in _DANGER:
        if pat.search(content):
            raise ValueError("blocked: the skill contains a dangerous command or a secret")
    return meta, body


def _history(d):
    sk = d / "SKILL.md"
    if sk.exists():
        h = d / ".history"
        h.mkdir(exist_ok=True)
        shutil.copy2(sk, h / (time.strftime("%Y%m%dT%H%M%S") + f"-{int(time.time()*1000)%1000:03d}.md"))


BUNDLED = pathlib.Path(__file__).parent / "bundled"


def install_bundled(uid):
    """Copy the skills that ship with TiTia into a user's skills folder, once each.

    A marker file remembers which ones were already offered, so a skill the person deleted or
    edited is never put back or overwritten. Skills added in a later version are copied next time.
    """
    root = _root(uid)
    mark = root.parent / "bundled-skills.json"
    try:
        done = set(json.loads(mark.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        done = set()
    if not BUNDLED.is_dir():
        return []
    added = []
    for src in sorted(BUNDLED.iterdir()):
        if not (src / "SKILL.md").is_file() or src.name in done:
            continue
        dest = root / src.name
        if not dest.exists():
            dest.mkdir()
            shutil.copy2(src / "SKILL.md", dest / "SKILL.md")   # no .agent-created marker: the curator leaves these alone
            added.append(src.name)
        done.add(src.name)
    if added or not mark.exists():
        mark.write_text(json.dumps(sorted(done)), encoding="utf-8")
    return added


def list_skills(uid):
    install_bundled(uid)
    out = []
    for d in sorted(_root(uid).iterdir()):
        sk = d / "SKILL.md"
        if d.is_dir() and sk.exists():
            try:
                meta, _ = parse(sk.read_text(encoding="utf-8"))
            except ValueError:
                continue
            out.append({"name": d.name, "description": meta.get("description", ""),
                        "agent_created": (d / ".agent-created").exists()})
    return out


def read(uid, name):
    if not NAME_RE.match(name or ""):
        raise ValueError("bad skill name")
    sk = _root(uid) / name / "SKILL.md"
    if not sk.exists():
        raise ValueError(f"no skill named {name}")
    return sk.read_text(encoding="utf-8")


def create(uid, name, content, agent_created=True, check_similar=True):
    meta, _ = validate(name, content)
    d = _root(uid) / name
    if d.exists():
        raise ValueError(f"skill {name} already exists; use patch or edit")
    for other in (list_skills(uid) if check_similar else []):  # do not make near-duplicates
        sim = difflib.SequenceMatcher(None, other["description"].lower(), meta["description"].lower()).ratio()
        if sim >= 0.85 or other["name"] == name:
            raise ValueError(f"too similar to existing skill {other['name']}; patch that one instead")
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(content, encoding="utf-8")
    if agent_created:
        (d / ".agent-created").write_text("", encoding="utf-8")
    return {"ok": True, "message": f"Created skill {name}"}


def edit(uid, name, content):
    validate(name, content)
    d = _root(uid) / name
    if not (d / "SKILL.md").exists():
        raise ValueError(f"no skill named {name}")
    _history(d)
    (d / "SKILL.md").write_text(content, encoding="utf-8")
    return {"ok": True, "message": f"Rewrote skill {name} (old version kept in .history)"}


def patch(uid, name, old, new):
    text = read(uid, name)
    if text.count(old) != 1:
        raise ValueError(f"old_text must appear exactly once (found {text.count(old)})")
    return edit(uid, name, text.replace(old, new))


def delete(uid, name, agent_only=True):
    d = _root(uid) / name
    if not (d / "SKILL.md").exists():
        raise ValueError(f"no skill named {name}")
    if agent_only and not (d / ".agent-created").exists():
        raise ValueError("the agent may delete only skills it created itself")
    trash = _root(uid).parent / "skills-trash"
    trash.mkdir(exist_ok=True)
    shutil.move(str(d), str(trash / f"{name}-{int(time.time())}"))
    return {"ok": True, "message": f"Deleted skill {name} (moved to skills-trash)"}
