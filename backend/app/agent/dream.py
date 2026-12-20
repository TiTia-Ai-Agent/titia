"""Dreaming: tidy up memory from what you talked about lately. Nothing changes until you accept the proposal.

Stage 1 reads only YOUR messages from recent chats and lists lasting facts and preferences (not today's chores).
Stage 2 merges those with the notes already saved: removes duplicates, fixes things that changed, keeps it inside the size limit.
You see the old and the new text side by side, and you choose. The old text is kept in memories/.history so it can be put back.
"""
import json
import re
import time

from ..memory import files, sessions
from . import llm

STAGE1 = ("Below are messages a person wrote to their assistant. List only LASTING facts about the person, their people, work, "
          "tools or preferences that will still matter in a month. Skip one-off requests, moods, and anything about today's task. "
          "Do not guess. One short line each, starting with '- '. If there is nothing lasting, write exactly: NONE")
STAGE2 = ("You keep two short note files for an assistant. MEMORY is about the work, tools and projects; USER is about the person and "
          "how they like things done. Merge the NEW facts into the CURRENT notes. Rules: keep every current fact unless a new fact "
          "contradicts it; merge duplicates; keep each note short and plain; never invent; MEMORY must stay under {mem} characters and "
          "USER under {usr}. Answer with JSON only: {{\"memory\": [\"...\"], \"user\": [\"...\"]}} (each item is one note without the dash).")


def _recent_user_text(uid, since, max_chars=14000):
    out, total = [], 0
    for s in sessions.list_sessions(uid, 60):
        if s["updated"] < since or s["platform"] in ("delegate", "kanban", "cron", "heartbeat"):
            continue
        for m in sessions.ui_messages(uid, s["id"]):
            if m["role"] == "user" and not m.get("goal") and len(m["content"]) > 3 and not m["content"].startswith("/"):
                line = m["content"].strip()[:500]
                total += len(line)
                out.append(line)
                if total > max_chars:
                    return out
    return out


def _lines(text):
    return [ln.strip()[2:].strip() for ln in text.splitlines() if ln.strip().startswith("- ")]


def propose(uid, days=14, provider=None):
    provider = provider or llm.get_provider()
    if provider.name == "demo":
        raise ValueError("Dreaming needs a real model. Add one under Models first.")
    since = time.time() - days * 86400
    msgs = _recent_user_text(uid, since)
    if not msgs:
        return {"changed": False, "message": f"No chats in the last {days} days to learn from.", "msgs": 0}
    meta = {"uid": uid, "purpose": "dream"}
    r1 = provider.chat("You extract facts. Output only the list.", [{"role": "user", "content": STAGE1 + "\n\nMESSAGES:\n" + "\n".join("- " + m for m in msgs)}], [], meta=meta)
    cand = (r1.get("text") or "").strip()
    if not cand or cand.upper().startswith("NONE"):
        return {"changed": False, "message": "Nothing new and lasting in those chats.", "msgs": len(msgs)}
    cur_mem, cur_usr = files.read(uid, "MEMORY.md"), files.read(uid, "USER.md")
    prompt = (STAGE2.format(mem=files.CAPS["MEMORY.md"] - 100, usr=files.CAPS["USER.md"] - 60) +
              f"\n\nCURRENT MEMORY:\n{cur_mem or '(empty)'}\n\nCURRENT USER:\n{cur_usr or '(empty)'}\n\nNEW FACTS:\n{cand[:3000]}")
    r2 = provider.chat("You merge notes. Output JSON only.", [{"role": "user", "content": prompt}], [], meta=meta)
    m = re.search(r"\{.*\}", r2.get("text") or "", re.S)
    try:
        data = json.loads(m.group(0))
        new_mem = "".join(f"- {str(x).strip()}\n" for x in data["memory"] if str(x).strip())
        new_usr = "".join(f"- {str(x).strip()}\n" for x in data["user"] if str(x).strip())
    except (AttributeError, ValueError, KeyError, TypeError):
        raise ValueError("The model did not answer in the expected form. Nothing was changed. Try again.") from None
    for name, txt in (("MEMORY.md", new_mem), ("USER.md", new_usr)):
        if len(txt) > files.CAPS[name]:
            raise ValueError(f"The proposal for {name} is too long ({len(txt)}/{files.CAPS[name]}). Nothing was changed. Try again.")
        bad = files.scan(txt)
        if bad:
            raise ValueError(bad)
    return {"changed": new_mem != cur_mem or new_usr != cur_usr, "msgs": len(msgs), "candidates": _lines(cand),
            "current": {"memory": cur_mem, "user": cur_usr}, "proposed": {"memory": new_mem, "user": new_usr},
            "message": "Here is what I would change. Nothing is saved until you accept."}


def apply(uid, memory_text, user_text):
    for name, txt in (("MEMORY.md", memory_text), ("USER.md", user_text)):
        if txt is not None and (len(txt) > files.CAPS[name] or files.scan(txt)):
            raise ValueError(f"{name} is too long or looks unsafe. Nothing was changed.")
    stamp = snapshot(uid)
    for name, txt in (("MEMORY.md", memory_text), ("USER.md", user_text)):
        if txt is not None:
            files.write(uid, name, txt)
    return {"ok": True, "stamp": stamp}


def snapshot(uid):
    """Keep the old text before a dream is applied. Returns the stamp."""
    hist = files.user_dir(uid) / "memories" / ".history"
    hist.mkdir(exist_ok=True)
    t = time.time()
    while (hist / (time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + "-MEMORY.md")).exists():
        t += 1                                  # two snapshots in the same second must never overwrite each other
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(t))
    for name in ("MEMORY.md", "USER.md"):
        (hist / f"{stamp}-{name}").write_text(files.read(uid, name), encoding="utf-8")
    for old in sorted(hist.glob("*"))[:-20]:
        old.unlink()
    return stamp


def history(uid):
    hist = files.user_dir(uid) / "memories" / ".history"
    stamps = sorted({p.name[:15] for p in hist.glob("*")}, reverse=True) if hist.exists() else []
    return stamps


def restore(uid, stamp):
    if not re.fullmatch(r"\d{8}-\d{6}", stamp or ""):
        raise ValueError("bad version")
    hist = files.user_dir(uid) / "memories" / ".history"
    a, b = hist / f"{stamp}-MEMORY.md", hist / f"{stamp}-USER.md"
    if not a.exists() or not b.exists():
        raise ValueError("that version does not exist")
    snapshot(uid)
    files.write(uid, "MEMORY.md", a.read_text(encoding="utf-8"))
    files.write(uid, "USER.md", b.read_text(encoding="utf-8"))
