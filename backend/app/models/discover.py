"""Ask a provider which models it has (GET /models) and test a connection."""
import json
import time

from .. import security
from . import catalog, client, connections


def _norm(item):
    mid = item.get("id") or item.get("name") or ""
    if mid.startswith("models/"):        # Google lists "models/gemini-..."; chat calls use the bare name
        mid = mid[len("models/"):]
    pricing = item.get("pricing") or {}
    free = mid.endswith(":free")
    try:
        if pricing and float(pricing.get("prompt", 1)) == 0 and float(pricing.get("completion", 1)) == 0:
            free = True
    except (TypeError, ValueError):
        pass
    params = item.get("supported_parameters")
    return {"id": mid, "name": item.get("name") or item.get("display_name") or mid,
            "context_length": item.get("context_length") or (item.get("top_provider") or {}).get("context_length") or 0,
            "free": free, "tools": ("tools" in params) if isinstance(params, list) else None}


def list_models(cid):
    c = connections.get(cid)
    if not c:
        raise ValueError("unknown connection")
    key = connections.pick(cid) or {"secret": ""}
    if c["mode"] == "anthropic":
        headers = {"x-api-key": key["secret"], "anthropic-version": "2023-06-01"}
        url = c["base_url"] + "/v1/models?limit=100"
    else:
        headers = {"Authorization": f"Bearer {key['secret']}"} if key["secret"] else {}
        url = c["base_url"] + "/models"
    with client.request(url, headers, None, timeout=20, method="GET") as r:
        data = json.loads(r.read())
    items = data.get("data") if isinstance(data, dict) else data
    models = [_norm(i) for i in (items or []) if isinstance(i, dict)]
    models.sort(key=lambda m: (not m["free"], m["id"]))
    return models


def test(cid, model):
    """Send a tiny request. Returns {"ok", "ms", "reply"/"error", "tools"}."""
    c = connections.get(cid)
    if not c:
        raise ValueError("unknown connection")
    key = connections.pick(cid)
    if key is None:
        return {"ok": False, "error": "no healthy API key on this connection (add one, or reset cooldowns)"}
    t0 = time.time()
    try:
        r = client.chat(c["mode"], base=c["base_url"], key=key["secret"], model=model,
                        system="Reply with the single word: pong", messages=[{"role": "user", "content": "ping"}],
                        tools=[], max_tokens=16, extra_body=c.get("extra_body"), timeout=45)
        connections.report(cid, key["id"], "ok")
        return {"ok": True, "ms": int((time.time() - t0) * 1000), "reply": r["text"][:80]}
    except client.ProviderError as e:
        connections.report(cid, key["id"], e.status or 599)
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "error": security.redact(str(e)), "status": e.status}


def provider_info(cid):
    c = connections.get(cid)
    return catalog.BY_ID.get(c["provider"], {}) if c else {}
