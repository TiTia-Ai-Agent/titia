"""Settings store: one JSON file (data/config.json) that the dashboard edits. Secrets never live here."""
import copy
import json
import os
import threading

from . import config

DEFAULT_TOOLSETS = ["web", "file", "terminal", "code", "memory", "skills", "history", "todo", "clarify",
                    "delegation", "cron", "messaging", "mcp", "knowledge"]

DEFAULTS = {
    "model": {"connection": "", "model": "", "context_length": 0, "max_tokens": 4096},
    "fallbacks": [],  # [{"connection": id, "model": name}]
    "approvals": {"mode": "manual", "timeout": 120, "cron_mode": "deny"},
    "command_allowlist": [],
    "toolsets": {  # enabled toolsets per platform; "default" is used when a platform has no entry
        "default": DEFAULT_TOOLSETS,
        # Scripts and other apps that use your API key get a smaller, safer set by default.
        "api": ["web", "memory", "skills", "history", "todo", "clarify", "mcp", "knowledge"],
        "cron": [t for t in DEFAULT_TOOLSETS if t not in ("cron", "clarify", "messaging")],
    },
    "terminal": {"timeout": 60},
    "delegation": {"max_iterations": 30, "max_concurrent_children": 3, "max_spawn_depth": 1,
                   "child_timeout_seconds": 600},
    "compression": {"enabled": True, "threshold": 0.5, "keep_last": 8},
    "mcp_servers": {},
    "security": {"website_blocklist": [], "allow_private_urls": False},
    "channels": {
        "telegram": {"enabled": True, "allowed": [], "pairing": True},
        "whatsapp": {"enabled": False, "allowed": [], "pairing": True, "phone_number_id": ""},
    },
    "cron": {"enabled": True},
    "scheduler": {"timezone": "UTC"},
    "agent": {"max_steps": 0, "nudge_every": 0, "personality": "", "self_check": False,
              "cheap": {"connection": "", "model": ""}, "cheap_max_chars": 200},  # 0 = use environment defaults
    "goals": {"max_turns": 20},
    "checkpoints": {"enabled": True, "keep": 50},
    "curator": {"enabled": True, "interval_hours": 168, "min_idle_hours": 2, "stale_after_days": 30,
                "archive_after_days": 90, "consolidate": False},
    "budget": {"monthly_tokens": 0, "warn_at": 0.8},          # 0 = no cap
    "governance": {"autonomy": "supervised", "audit": True},   # observer | supervised | full
    "heartbeat": {"enabled": False, "every_minutes": 30, "active_from": "08:00", "active_to": "22:00", "deliver_to": "", "last_run": 0,
                  "last_result": "", "last_text": ""},
    "hooks": {"outbound": [], "inbound": [], "shell": [], "file_enabled": []},
    "kanban": {"enabled": True, "max_workers": 2, "max_retries": 3, "notify": ""},
}

_lock = threading.RLock()
_cache = None


def _path():
    return config.DATA_DIR / "config.json"


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict) and k != "mcp_servers":
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def _load():
    global _cache
    with _lock:
        data = copy.deepcopy(DEFAULTS)
        p = _path()
        if p.exists():
            try:
                _merge(data, json.loads(p.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
        _cache = data
        return data


def all():
    with _lock:
        return copy.deepcopy(_cache if _cache is not None else _load())


def get(path, default=None):
    cur = _cache if _cache is not None else _load()
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return copy.deepcopy(cur)


def update(changes):
    """Deep-merge a dict of changes and save atomically. Returns the new settings."""
    with _lock:
        data = copy.deepcopy(_cache if _cache is not None else _load())
        _merge(data, changes)
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _path())
        globals()["_cache"] = data
        return copy.deepcopy(data)


def set_path(path, value):
    parts = path.split(".")
    change = cur = {}
    for p in parts[:-1]:
        cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value
    return update(change)


def reset_cache():
    global _cache
    with _lock:
        _cache = None


# ---------------------------------------------------------------- secrets (channel tokens, search keys)
SECRET_NAMES = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "WHATSAPP_TOKEN", "WHATSAPP_VERIFY_TOKEN",
                "WHATSAPP_APP_SECRET", "TAVILY_API_KEY", "BRAVE_API_KEY", "SEARXNG_URL")


def _secret_file():
    return config.DATA_DIR / "secrets.json"


def _secrets():
    try:
        return json.loads(_secret_file().read_text(encoding="utf-8")) if _secret_file().exists() else {}
    except (OSError, ValueError):
        return {}


def secret(name):
    """Environment first, then the file written from the dashboard."""
    return os.environ.get(name) or _secrets().get(name, "")


def secret_set(name, value):
    if name not in SECRET_NAMES:
        raise ValueError("unknown setting")
    with _lock:
        d = _secrets()
        if value:
            d[name] = value.strip()
        else:
            d.pop(name, None)
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _secret_file().with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.chmod(0o600)
        os.replace(tmp, _secret_file())


def secret_overview():
    from . import security
    f = _secrets()
    return [{"name": n, "set": bool(secret(n)), "source": "environment" if os.environ.get(n) else ("saved" if n in f else "none"),
             "preview": security.mask(secret(n)) if secret(n) and n != "SEARXNG_URL" else (secret(n) or "")} for n in SECRET_NAMES]
