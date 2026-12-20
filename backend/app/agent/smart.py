"""Small pieces of judgement around the agent loop.

- RepeatGuard: stops the model from calling the same tool with the same arguments again and again
  when it keeps getting the same answer (a common way for agents to burn tokens and time).
- cheap_provider: sends short, simple messages to a cheaper model when one is set (the main model still
  handles anything that needs tools, code or long thinking).
- self_check: one extra look at the final answer against what the tools returned, when switched on.
"""
import hashlib
import json
import re

from .. import store
from ..models import router

_HARD = re.compile(r"```|https?://|\b(code|debug|analy[sz]e|research|compare|plan|summari[sz]e|step by step|explain|write|build|fix|"
                   r"translate|calculate|search|find|schedule|remind|delegate|delete|install|run|file|folder|email)\b", re.I)


class RepeatGuard:
    """Blocks a third identical call when the first two gave the same result."""

    def __init__(self):
        self.seen = {}

    @staticmethod
    def _sig(name, args):
        return name + ":" + json.dumps(args, sort_keys=True, default=str)

    def blocked(self, name, args):
        h = self.seen.get(self._sig(name, args), [])
        if len(h) >= 2 and h[-1] == h[-2]:
            return (f"You already called {name} twice with exactly these arguments and got the same result both times. "
                    "Do not call it again. Use what you have, try a different approach, or tell the person what is blocking you.")
        return None

    def record(self, name, args, result):
        self.seen.setdefault(self._sig(name, args), []).append(hashlib.sha1(str(result).encode("utf-8", "replace")).hexdigest())


def cheap_provider(text, goal_active=False):
    """A Router for the cheap model when this message looks simple, else None."""
    ag = store.get("agent") or {}
    c = ag.get("cheap") or {}
    if not (c.get("connection") and c.get("model")) or goal_active:
        return None
    text = (text or "").strip()
    if not text or len(text) > int(ag.get("cheap_max_chars") or 200) or text.count("\n") > 2 or _HARD.search(text):
        return None
    return router.Router([{"connection": c["connection"], "model": c["model"], "context_length": 0, "max_tokens": 1024}])


CHECK_PROMPT = (
    "Internal check (the person will not see this prompt). Compare your last answer with what the tools actually returned and with what the "
    "person asked. If every claim is supported and nothing they asked for is missing, reply with exactly: OK\n"
    "Otherwise reply with the corrected answer only, written for the person."
)


def self_check(provider, system, messages, abort=None, meta=None):
    """Returns a corrected answer, or None when the draft stands. Never raises: a failed check keeps the draft."""
    try:
        reply = provider.chat(system, messages + [{"role": "user", "content": CHECK_PROMPT}], [], on_token=None, abort=abort, meta=meta)
    except Exception:  # noqa: BLE001 - a check must never break the answer
        return None
    text = (reply.get("text") or "").strip()
    if not text or text.upper().rstrip(".! ") == "OK" or text.upper().startswith("OK\n") or reply.get("tool_calls"):
        return None
    return text
