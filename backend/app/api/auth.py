"""API keys. The master key (AGENT_API_KEY or data/.api_key) is the admin key the apps use.
Extra keys are made in the dashboard, stored only as hashes, shown once, and can be revoked.
Scopes: admin (everything) | chat (talk to the agent: chat, runs, sessions, memory read). Chat keys cannot change settings."""
import hashlib
import hmac
import json
import secrets
import threading
import time

from .. import config
from . import accounts

_lock = threading.Lock()
_fails = {}  # ip -> [timestamps]
LIMIT, WINDOW = 10, 60


def _file():
    return config.DATA_DIR / "apikeys.json"


def _load():
    try:
        return json.loads(_file().read_text(encoding="utf-8")) if _file().exists() else []
    except (OSError, ValueError):
        return []


def _save(rows):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(_file())


def _hash(k):
    return hashlib.sha256(k.encode()).hexdigest()


def create(name, scope="chat"):
    if scope not in ("admin", "chat"):
        raise ValueError("scope must be admin or chat")
    key = "titia_" + secrets.token_urlsafe(30)
    row = {"id": secrets.token_hex(4), "name": (name or "key").strip()[:40], "scope": scope, "hash": _hash(key),
           "prefix": key[:9], "created": time.time(), "last_used": None}
    with _lock:
        rows = _load()
        if len(rows) >= 30:
            raise ValueError("too many API keys (limit 30)")
        _save(rows + [row])
    return key, {k: v for k, v in row.items() if k != "hash"}


def list_keys():
    return [{k: v for k, v in r.items() if k != "hash"} for r in _load()]


def revoke(kid):
    with _lock:
        rows = _load()
        _save([r for r in rows if r["id"] != kid])
        return len(rows) != len(_load())


def too_many_failures(ip):
    now = time.time()
    with _lock:
        hits = [t for t in _fails.get(ip, []) if now - t < WINDOW]
        _fails[ip] = hits
        return len(hits) >= LIMIT


def _fail(ip):
    with _lock:
        _fails.setdefault(ip, []).append(time.time())


def check(token, master, ip="?"):
    """Returns 'admin', 'chat', or None."""
    if config.AUTH_OFF:
        return "admin"
    if too_many_failures(ip):
        return "limited"
    if token and hmac.compare_digest(token, master):
        return "admin"
    if token and token.startswith(accounts.PREFIX):          # a browser session from the user name + password login
        if accounts.valid_session(token):
            return "admin"
    elif token and token.startswith(("titia_", "mira_")):   # mira_ keys were made before the product was renamed
        h = _hash(token)
        with _lock:
            rows = _load()
            for r in rows:
                if hmac.compare_digest(r["hash"], h):
                    if not r["last_used"] or time.time() - r["last_used"] > 60:
                        r["last_used"] = time.time()
                        _save(rows)
                    return r["scope"]
    _fail(ip)
    return None
