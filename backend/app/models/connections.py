"""Model connections: a provider + base URL + a pool of API keys, with rotation and cooldowns.

Stored in data/connections.json (chmod 600). Secrets are never returned by public(); only a masked tail.
Strategies (same as Hermes credential pools): fill_first, round_robin, least_used, random.
Cooldowns: 429 twice in a row -> 1 hour, 402 -> 24 hours, 401/403 -> 24 hours (key marked invalid).
"""
import json
import os
import random
import threading
import time
import uuid

from .. import config, security
from . import catalog

_lock = threading.RLock()
STRATEGIES = ("fill_first", "round_robin", "least_used", "random")
COOLDOWN = {429: 3600, 402: 86400, 401: 86400, 403: 86400}


def _path():
    return config.DATA_DIR / "connections.json"


def _load():
    p = _path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {"connections": {}}


def _save(data):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, _path())


def _new_key(secret, label="", env=""):
    return {"id": uuid.uuid4().hex[:8], "label": label, "secret": secret, "env": env, "cooldown_until": 0,
            "invalid": False, "requests": 0, "errors": 0, "last_status": None, "consecutive_429": 0, "added": time.time()}


def _secret_of(key):
    return os.environ.get(key["env"], "") if key.get("env") else key.get("secret", "")


def _public_key(k):
    s = _secret_of(k)
    now = time.time()
    return {"id": k["id"], "label": k.get("label") or ("from " + k["env"] if k.get("env") else ""), "tail": security.mask(s),
            "source": "env" if k.get("env") else "dashboard", "requests": k.get("requests", 0),
            "errors": k.get("errors", 0), "last_status": k.get("last_status"), "invalid": k.get("invalid", False),
            "cooldown_seconds": max(0, int(k.get("cooldown_until", 0) - now))}


def _public(c):
    prov = catalog.BY_ID.get(c["provider"], {})
    return {"id": c["id"], "provider": c["provider"], "provider_name": prov.get("name", c["provider"]),
            "label": c.get("label", ""), "base_url": c["base_url"], "mode": c["mode"], "strategy": c["strategy"],
            "enabled": c.get("enabled", True), "needs_key": prov.get("needs_key", False),
            "keys": [_public_key(k) for k in c["keys"]], "extra_body": c.get("extra_body") or {}}


def list_public():
    with _lock:
        return [_public(c) for c in _load()["connections"].values()]


def get(cid):
    """Internal: full record including secrets."""
    with _lock:
        return _load()["connections"].get(cid)


def get_public(cid):
    c = get(cid)
    return _public(c) if c else None


def add(provider, label="", base_url="", api_key="", strategy="fill_first", extra_body=None, env=""):
    prov = catalog.BY_ID.get(provider)
    if not prov:
        raise ValueError(f"unknown provider: {provider}")
    base = (base_url or prov["base_url"]).strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")
    if strategy not in STRATEGIES:
        raise ValueError("strategy must be one of: " + ", ".join(STRATEGIES))
    with _lock:
        data = _load()
        cid = uuid.uuid4().hex[:8]
        keys = []
        if api_key:
            keys.append(_new_key(api_key.strip(), "key 1"))
        elif env:
            keys.append(_new_key("", env=env))
        data["connections"][cid] = {"id": cid, "provider": provider, "label": label or prov["name"], "base_url": base,
                                    "mode": prov["mode"], "strategy": strategy, "enabled": True, "keys": keys,
                                    "extra_body": extra_body or {}, "rr": 0}
        _save(data)
        return cid


def update(cid, **fields):
    allowed = {"label", "base_url", "strategy", "enabled", "extra_body"}
    with _lock:
        data = _load()
        c = data["connections"].get(cid)
        if not c:
            raise ValueError("unknown connection")
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "strategy" and v not in STRATEGIES:
                raise ValueError("bad strategy")
            if k == "base_url":
                v = str(v).strip().rstrip("/")
                if not v.startswith(("http://", "https://")):
                    raise ValueError("base_url must start with http:// or https://")
            c[k] = v
        _save(data)


def remove(cid):
    with _lock:
        data = _load()
        data["connections"].pop(cid, None)
        _save(data)


def add_key(cid, secret, label=""):
    if not secret or len(secret.strip()) < 4:
        raise ValueError("the API key looks empty")
    with _lock:
        data = _load()
        c = data["connections"].get(cid)
        if not c:
            raise ValueError("unknown connection")
        k = _new_key(secret.strip(), label or f"key {len(c['keys']) + 1}")
        c["keys"].append(k)
        _save(data)
        return k["id"]


def remove_key(cid, key_id):
    with _lock:
        data = _load()
        c = data["connections"].get(cid)
        if c:
            c["keys"] = [k for k in c["keys"] if k["id"] != key_id]
            _save(data)


def reset(cid):
    """Clear cooldowns and invalid flags."""
    with _lock:
        data = _load()
        c = data["connections"].get(cid)
        if c:
            for k in c["keys"]:
                k.update(cooldown_until=0, invalid=False, consecutive_429=0)
            _save(data)


def pick(cid, exclude=()):
    """Choose the next healthy key. Returns {"id", "secret"} or None when every key is cooling down."""
    with _lock:
        data = _load()
        c = data["connections"].get(cid)
        if not c or not c.get("enabled", True):
            return None
        prov = catalog.BY_ID.get(c["provider"], {})
        if not c["keys"]:
            return {"id": "none", "secret": ""} if not prov.get("needs_key", True) else None
        now = time.time()
        ok = [k for k in c["keys"] if k["id"] not in exclude and not k.get("invalid")
              and k.get("cooldown_until", 0) <= now and _secret_of(k)]
        if not ok:
            return None
        s = c.get("strategy", "fill_first")
        if s == "round_robin":
            c["rr"] = (c.get("rr", 0) + 1) % len(ok)
            k = ok[c["rr"] % len(ok)]
            _save(data)
        elif s == "least_used":
            k = min(ok, key=lambda x: x.get("requests", 0))
        elif s == "random":
            k = random.choice(ok)
        else:
            k = ok[0]
        return {"id": k["id"], "secret": _secret_of(k)}


def report(cid, key_id, status):
    """status: "ok" or an HTTP status code. Updates counters and cooldowns."""
    with _lock:
        data = _load()
        c = data["connections"].get(cid)
        if not c:
            return
        for k in c["keys"]:
            if k["id"] != key_id:
                continue
            k["requests"] = k.get("requests", 0) + 1
            k["last_status"] = status
            if status == "ok":
                k["consecutive_429"] = 0
            else:
                k["errors"] = k.get("errors", 0) + 1
                if status == 429:
                    k["consecutive_429"] = k.get("consecutive_429", 0) + 1
                    if k["consecutive_429"] >= 2:
                        k["cooldown_until"] = time.time() + COOLDOWN[429]
                elif status in (402, 401, 403):
                    k["cooldown_until"] = time.time() + COOLDOWN[status]
                    if status in (401, 403):
                        k["invalid"] = True
            _save(data)
            return


def seed_from_env():
    """Create connections for provider keys found in the environment (e.g. OPENROUTER_API_KEY).
    The key stays in the environment; only its variable name is stored."""
    made = []
    with _lock:
        data = _load()
        have = {(c["provider"], k.get("env")) for c in data["connections"].values() for k in c["keys"] if k.get("env")}
        for prov in catalog.PROVIDERS:
            name = prov.get("env")
            if not name or not prov.get("needs_key") or not os.environ.get(name) or (prov["id"], name) in have:
                continue
            cid = uuid.uuid4().hex[:8]
            base = prov["base_url"]
            if prov["id"] == "openai" and os.environ.get("OPENAI_BASE_URL"):
                base = os.environ["OPENAI_BASE_URL"].rstrip("/")
            data["connections"][cid] = {"id": cid, "provider": prov["id"], "label": prov["name"] + " (from environment)",
                                        "base_url": base, "mode": prov["mode"], "strategy": "fill_first",
                                        "enabled": True, "keys": [_new_key("", env=name)], "extra_body": {}, "rr": 0}
            made.append((prov["id"], cid))
        if made:
            _save(data)
    return made
