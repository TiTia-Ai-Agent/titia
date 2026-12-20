"""Context compression. When a long chat nears the model's limit, older turns are replaced by a summary
that the model writes. The last few messages stay word for word. Nothing is deleted from history:
search still finds the old messages."""
import json

from .. import store
from ..memory import sessions
from ..models.client import estimate_tokens

DEFAULT_WINDOW = 32000

SUMMARY_PROMPT = (
    "Write a summary of the conversation above so that you can continue it later without the original. "
    "Keep: what the person wants, decisions made, facts they gave, files created, commands that mattered, "
    "open questions and the next step. Be concrete and short (under 400 words). Write only the summary.")


def window(provider):
    return int(store.get("model.context_length") or getattr(provider, "context_length", 0) or DEFAULT_WINDOW)


def too_big(messages, system, provider):
    cfg = store.get("compression") or {}
    if not cfg.get("enabled", True):
        return False
    return estimate_tokens(system) + estimate_tokens(messages) > window(provider) * float(cfg.get("threshold", 0.5))


def compress(uid, sid, provider, system):
    """Summarise everything except the last keep_last messages. Returns True if the chat shrank."""
    cfg = store.get("compression") or {}
    keep = max(4, int(cfg.get("keep_last", 8)))
    rows = list(sessions.rows_after_summary(uid, sid))
    if len(rows) <= keep + 2:
        return False
    cut = len(rows) - keep
    while cut < len(rows) and rows[cut]["role"] != "user":  # start the kept part at a user message
        cut += 1
    if cut <= 1 or cut >= len(rows):
        return False
    head = rows[:cut]
    old = sessions.get(uid, sid).get("summary")
    transcript = sessions._neutral(head)
    if old:
        transcript = [{"role": "user", "content": "[Earlier summary]\n" + old}, {"role": "assistant", "content": "ok"}] + transcript
    transcript = [m for m in transcript]
    # tool results can be huge: keep them short for the summariser
    for m in transcript:
        if m["role"] == "tool" and len(m["content"]) > 1500:
            m["content"] = m["content"][:1500] + "…"
    transcript.append({"role": "user", "content": SUMMARY_PROMPT})
    reply = provider.chat(system, transcript, [], meta={"session_id": sid, "uid": uid, "purpose": "compress"})
    summary = (reply.get("text") or "").strip()
    if not summary:
        return False
    sessions.set_summary(uid, sid, summary, head[-1]["id"])
    return True
