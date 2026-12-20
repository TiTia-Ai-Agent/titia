"""The model the agent talks to. Real models go through models.router; with no model set up, a demo is used.

Every provider object has: name, model, chat(system, messages, tools, on_token=None, abort=None, meta=None).
Messages use a neutral format:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "args"}]}
  {"role": "tool", "content": str, "tool_call_id": str, "name": str}
"""
from ..models import router
from ..models.client import Aborted, ProviderError  # noqa: F401 - re-exported


def get_provider():
    r = router.get_router()
    if r:
        return r
    from . import demo
    return demo
