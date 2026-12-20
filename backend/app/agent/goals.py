"""Persistent goals (/goal). Give TiTia a standing goal and it keeps working, turn after turn, until a separate
"judge" call says the goal is done, you pause it, or the turn budget runs out.

Safety rules (same idea as Hermes):
- The judge is fail-open: if it errors, we continue. The turn budget is the real brake (default 20).
- If the agent needs an answer from the person, the judge says wait and the loop parks until the person writes.
- The goal text is checked like any other memory text (no prompt-injection patterns).
"""
import json
import re
import time

from .. import hooks, store
from ..memory import files, sessions
from . import llm

KEY = "goal"
DEFAULT_MAX = 20
MAX_TEXT = 2000

JUDGE_SYSTEM = (
    "You are a strict judge. You are given a goal and the assistant's latest reply. "
    "Decide if the goal is fully achieved based ONLY on the reply. A plan, a promise, or a partial result is NOT done. "
    "If the assistant is asking the person a question and cannot go on without the answer, set wait to true. "
    'Reply with JSON only: {"done": true|false, "wait": true|false, "reason": "one short sentence"}'
)

CONTINUE = (
    "[goal] Keep working toward this goal:\n{goal}\n\nJudge note: {reason}\n"
    "Do the next concrete step now. When the goal is fully done, say so clearly and summarise the result."
)


def get(uid, sid):
    return sessions.meta_get(uid, sid, KEY)


def _save(uid, sid, g):
    sessions.meta_set(uid, sid, KEY, g)
    return g


def set_goal(uid, sid, text, max_turns=None):
    text = (text or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"the goal must be 1 to {MAX_TEXT} characters")
    bad = files.scan(text)
    if bad:
        raise ValueError(bad)
    cap = int(max_turns or store.get("goals.max_turns") or DEFAULT_MAX)
    return _save(uid, sid, {"text": text, "status": "active", "turns": 0, "max": max(1, min(cap, 200)),
                            "reason": "", "created": time.time()})


def pause(uid, sid):
    g = get(uid, sid)
    if not g:
        raise ValueError("there is no goal in this chat")
    g["status"] = "paused"
    return _save(uid, sid, g)


def resume(uid, sid):
    g = get(uid, sid)
    if not g:
        raise ValueError("there is no goal in this chat")
    g.update(status="active", turns=0)
    return _save(uid, sid, g)


def clear(uid, sid):
    had = bool(get(uid, sid))
    sessions.meta_set(uid, sid, KEY, None)
    return had


def describe(g):
    if not g:
        return "No goal in this chat. Set one with /goal <what you want done>."
    left = max(0, g["max"] - g["turns"])
    return (f"Goal ({g['status']}): {g['text']}\nTurns used: {g['turns']} of {g['max']} ({left} left)."
            + (f"\nLast judge note: {g['reason']}" if g.get("reason") else ""))


def judge(provider, goal_text, reply, sid=None, uid=None):
    """Returns ("done" | "continue" | "wait", reason). Never raises: a broken judge means continue."""
    if getattr(provider, "name", "") == "demo":
        return "done", "demo mode has no judge"
    prompt = f"GOAL:\n{goal_text}\n\nASSISTANT'S LATEST REPLY (last part):\n{(reply or '')[-4000:]}"
    try:
        out = provider.chat(JUDGE_SYSTEM, [{"role": "user", "content": prompt}], [],
                            meta={"session_id": sid, "uid": uid, "purpose": "goal_judge"})
    except llm.Aborted:
        raise
    except Exception as e:  # noqa: BLE001 - fail open
        return "continue", f"the judge could not answer ({type(e).__name__}); continuing"
    text = (out.get("text") or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    reason = str(data.get("reason") or "")[:300]
    if data.get("done") is True:
        return "done", reason or "the judge says the goal is achieved"
    if data.get("wait") is True:
        return "wait", reason or "waiting for your answer"
    return "continue", reason or "not finished yet"


def on_user_message(uid, sid):
    """A person writing again re-opens a goal that was waiting for them."""
    g = get(uid, sid)
    if g and g["status"] == "waiting":
        g["status"] = "active"
        _save(uid, sid, g)


def drive(uid, sid, first_final, run, emit, abort):
    """Called after a normal turn. Keeps going while the goal is active. run(prompt) runs one more turn."""
    final = first_final
    while True:
        g = get(uid, sid)
        if not g or g["status"] != "active":
            return final
        if abort.is_set():
            g["status"] = "paused"
            _save(uid, sid, g)
            emit("goal", {"status": "paused", "turn": g["turns"], "max": g["max"], "reason": "stopped by you"})
            return final
        verdict, reason = judge(llm.get_provider(), g["text"], final, sid, uid)
        g = get(uid, sid)  # it may have been paused or cleared while the judge was thinking
        if not g or g["status"] != "active":
            return final
        g["reason"] = reason
        if verdict == "done":
            g["status"] = "done"
            _save(uid, sid, g)
            emit("goal", {"status": "done", "turn": g["turns"], "max": g["max"], "reason": reason})
            hooks.emit("goal:done", uid, sid, goal=g["text"], turns=g["turns"], reason=reason)
            return final
        if verdict == "wait":
            g["status"] = "waiting"
            _save(uid, sid, g)
            emit("goal", {"status": "waiting", "turn": g["turns"], "max": g["max"], "reason": reason})
            hooks.emit("goal:waiting", uid, sid, goal=g["text"], question=reason)
            return final
        if g["turns"] >= g["max"]:
            g["status"] = "budget"
            _save(uid, sid, g)
            emit("goal", {"status": "budget", "turn": g["turns"], "max": g["max"],
                          "reason": f"Paused after {g['max']} turns. Send /goal resume to keep going or /goal clear to stop."})
            hooks.emit("goal:budget", uid, sid, goal=g["text"], turns=g["turns"])
            return final
        g["turns"] += 1
        _save(uid, sid, g)
        emit("goal", {"status": "continue", "turn": g["turns"], "max": g["max"], "reason": reason})
        final = run(CONTINUE.format(goal=g["text"], reason=reason or "keep going"))
