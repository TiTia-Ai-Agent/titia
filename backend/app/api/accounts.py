"""The admin account: a user name and a password for the web app.

* The password is stored only as a salted scrypt hash in DATA_DIR/admin.json (mode 0600).
* Signing in returns a session token ("titias_..."). Only its hash is stored (DATA_DIR/sessions.json),
  it expires after 30 days, and changing the password signs every session out.
* The master API key (sudo titia key) keeps working. It is the way back in if the password is lost.
"""
import hashlib
import hmac
import json
import secrets
import threading
import time

from .. import config

_lock = threading.Lock()
_fails = {}                      # ip -> [timestamps] of wrong passwords
LIMIT, WINDOW = 8, 300           # 8 wrong passwords per 5 minutes per address
SESSION_DAYS = 30
MAX_SESSIONS = 20
PREFIX = "titias_"
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/l/I


def _acct_file():
    return config.DATA_DIR / "admin.json"


def _sess_file():
    return config.DATA_DIR / "sessions.json"


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
    except (OSError, ValueError):
        return default


def _write(path, data):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)


def _scrypt(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def new_password():
    """16 characters in four groups, easy to read out and to type: kT7m-9Qpa-xR4n-Zs2w."""
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(4))


def _clean_user(name):
    name = (name or "").strip()
    if not (1 <= len(name) <= 40) or not all(c.isalnum() or c in "._-@" for c in name):
        raise ValueError("user name: 1 to 40 letters, digits or . _ - @")
    return name


def exists():
    return bool(_read(_acct_file(), {}).get("hash"))


def username():
    return _read(_acct_file(), {}).get("username") or ""


def _store(user, password):
    if len(password) < 10:
        raise ValueError("the password needs at least 10 characters")
    if len(password) > 200:
        raise ValueError("the password is too long (200 characters at most)")
    salt = secrets.token_bytes(16)
    _write(_acct_file(), {"username": user, "salt": salt.hex(), "hash": _scrypt(password, salt).hex(), "updated": time.time()})
    _write(_sess_file(), [])         # every browser signs in again


def ensure(user="admin"):
    """Make the account if there is none. Returns (user, password) the first time, else None."""
    with _lock:
        if exists():
            return None
        pw = new_password()
        _store(_clean_user(user), pw)
        return _clean_user(user), pw


def reset(user=None):
    """New random password (and optionally a new user name). Returns (user, password)."""
    with _lock:
        user = _clean_user(user or username() or "admin")
        pw = new_password()
        _store(user, pw)
        return user, pw


def set_password(new, user=None):
    with _lock:
        user = _clean_user(user or username() or "admin")
        _store(user, new)
        return user


def _verify(user, password):
    a = _read(_acct_file(), {})
    if not a.get("hash"):
        return False
    ok_user = hmac.compare_digest((user or "").strip().lower().encode(), a["username"].lower().encode())
    got = _scrypt(password or "", bytes.fromhex(a["salt"]))          # always run the hash, so timing does not show which part was wrong
    return hmac.compare_digest(got.hex(), a["hash"]) and ok_user


def verify_current(password):
    return _verify(username(), password)


def too_many(ip):
    now = time.time()
    with _lock:
        hits = [t for t in _fails.get(ip, []) if now - t < WINDOW]
        _fails[ip] = hits
        return len(hits) >= LIMIT


def login(user, password, ip="?"):
    """Returns (token, expires) or raises ValueError('...'). Wrong answers are rate limited per address."""
    if not exists():
        raise ValueError("no admin account yet. On the server run: sudo titia password")
    if too_many(ip):
        raise PermissionError("too many wrong passwords; wait a few minutes (or sign in with the API key)")
    if not _verify(user, password):
        with _lock:
            _fails.setdefault(ip, []).append(time.time())
        raise ValueError("wrong user name or password")
    _fails.pop(ip, None)
    token = PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        rows = [r for r in _read(_sess_file(), []) if r["expires"] > now][-(MAX_SESSIONS - 1):]
        rows.append({"hash": hashlib.sha256(token.encode()).hexdigest(), "created": now, "expires": now + SESSION_DAYS * 86400, "ip": ip})
        _write(_sess_file(), rows)
    return token, now + SESSION_DAYS * 86400


def valid_session(token):
    if not token or not token.startswith(PREFIX):
        return False
    h = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    for r in _read(_sess_file(), []):
        if r["expires"] > now and hmac.compare_digest(r["hash"], h):
            return True
    return False


def logout(token):
    if not token or not token.startswith(PREFIX):
        return
    h = hashlib.sha256(token.encode()).hexdigest()
    with _lock:
        _write(_sess_file(), [r for r in _read(_sess_file(), []) if r["hash"] != h])
