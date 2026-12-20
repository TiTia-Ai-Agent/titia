"""Picks the model for a request: primary model, then fallbacks. Rotates API keys inside a connection.

Order of attempts (same idea as Hermes): keys in the same connection first, then the next fallback model.
A request that already streamed tokens is never retried elsewhere, so the person never sees duplicated text.
"""
import time

from .. import config, governance, security, store
from . import client, connections, usage
from .client import Aborted, ProviderError

SLEEP = time.sleep  # tests replace this


class Router:
    name = "router"

    def __init__(self, entries):
        self.entries = entries

    @property
    def model(self):
        return self.entries[0]["model"] if self.entries else ""

    @property
    def context_length(self):
        return self.entries[0].get("context_length") or 0 if self.entries else 0

    def chat(self, system, messages, tools, on_token=None, abort=None, meta=None):
        meta = meta or {}
        governance.enforce(meta)   # a reached monthly token cap stops every model call
        errors, streamed = [], {"yes": False}

        def tok(t):
            streamed["yes"] = True
            on_token(t)

        for entry in self.entries:
            c = connections.get(entry["connection"])
            if not c:
                errors.append(f"{entry['model']}: its connection was removed")
                continue
            label = f"{c.get('label') or c['provider']} / {entry['model']}"
            tried, same_key_retries = set(), {}
            while True:
                key = connections.pick(c["id"], exclude=tried)
                if key is None:
                    errors.append(f"{label}: no healthy API key (all are cooling down or invalid)")
                    break
                t0 = time.time()
                try:
                    reply = client.chat(
                        c["mode"], base=c["base_url"], key=key["secret"], model=entry["model"], system=system,
                        messages=messages, tools=tools, max_tokens=entry.get("max_tokens") or 4096,
                        extra_body=c.get("extra_body"), on_token=tok if on_token else None, abort=abort)
                    connections.report(c["id"], key["id"], "ok")
                    u = reply["usage"]
                    usage.record(meta.get("session_id"), c["id"], entry["model"], u["prompt"], u["completion"],
                                 int((time.time() - t0) * 1000), True, "", u.get("estimated"), uid=meta.get("uid"))
                    reply.update(model=entry["model"], connection=c["id"])
                    return reply
                except Aborted:
                    raise
                except ProviderError as e:
                    st = e.status
                    connections.report(c["id"], key["id"], st or 599)
                    usage.record(meta.get("session_id"), c["id"], entry["model"], 0, 0,
                                 int((time.time() - t0) * 1000), False, str(e), uid=meta.get("uid"))
                    errors.append(f"{label}: {security.redact(str(e))[:200]}")
                    if streamed["yes"]:
                        raise ProviderError(errors[-1], status=st) from None
                    if st == 429 and same_key_retries.get(key["id"], 0) < 1:
                        same_key_retries[key["id"]] = 1
                        SLEEP(min(e.retry_after or 1.0, 3.0))
                        continue
                    if (st is None or st >= 500) and same_key_retries.get(key["id"], 0) < 1:
                        same_key_retries[key["id"]] = 1
                        SLEEP(1.0)
                        continue
                    if st in (400, 404, 413, 422):
                        break  # the request itself is wrong for this model: try the next fallback model
                    tried.add(key["id"])
        raise ProviderError("No model could answer. " + " | ".join(errors[-4:]), status=None)


def entries():
    s = store.all()
    out = []
    m = s["model"]
    if m.get("connection") and m.get("model"):
        out.append({"connection": m["connection"], "model": m["model"],
                    "context_length": m.get("context_length") or 0, "max_tokens": m.get("max_tokens") or 4096})
    for f in s.get("fallbacks") or []:
        if f.get("connection") and f.get("model"):
            out.append({"connection": f["connection"], "model": f["model"], "context_length": f.get("context_length") or 0,
                        "max_tokens": f.get("max_tokens") or 4096})
    return out


def get_router():
    """Returns a Router, or None when no model is set up (demo mode)."""
    e = entries()
    return Router(e) if e else None


def bootstrap_from_env():
    """Old-style setup keeps working: AGENT_PROVIDER=anthropic|openai + AGENT_MODEL, and any *_API_KEY variable."""
    made = dict(connections.seed_from_env())
    if store.get("model.connection"):
        return
    prov = {"anthropic": "anthropic", "openai": "openai"}.get(config.PROVIDER)
    if prov and config.MODEL and prov in made:
        store.set_path("model", {"connection": made[prov], "model": config.MODEL, "context_length": 0, "max_tokens": 4096})
