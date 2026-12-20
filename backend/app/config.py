"""Settings. Everything comes from environment variables or a .env file next to backend/."""
import os
import pathlib
import secrets

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent  # titia-agent/


def _load_dotenv():
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def env(name, default=""):
    return os.environ.get(name, default)


DATA_DIR = pathlib.Path(env("DATA_DIR") or (ROOT / "data")).resolve()
WEB_DIR = ROOT / "web"
HOST = env("HOST", "127.0.0.1")
PORT = int(env("PORT", "8765"))
# Behind Caddy or nginx on this same machine: read the visitor's real address from X-Forwarded-For (only trusted from 127.0.0.1)
TRUST_PROXY = env("TRUST_PROXY", "").lower() in ("1", "true", "yes", "on")

def _version():
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


VERSION = _version()
AGENT_NAME = env("AGENT_NAME", "TiTia")
PROVIDER = env("AGENT_PROVIDER", "demo")  # demo | anthropic | openai
MODEL = env("AGENT_MODEL", "")
MAX_STEPS = int(env("AGENT_MAX_STEPS", "90"))
NUDGE_EVERY = int(env("AGENT_NUDGE_EVERY", "10"))
AUTH_OFF = env("AGENT_AUTH") == "off"  # local development only

TELEGRAM_TOKEN = env("TELEGRAM_BOT_TOKEN")
TELEGRAM_ALLOWED = {x.strip() for x in env("TELEGRAM_ALLOWED_USERS").split(",") if x.strip()}
TELEGRAM_WEBHOOK_SECRET = env("TELEGRAM_WEBHOOK_SECRET")

OWNER = "owner"  # single-user starter; folders are already per user (data/users/<id>)


def api_key():
    """Bearer key for the web app, mobile app and scripts."""
    k = env("AGENT_API_KEY")
    if k:
        return k
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    p = DATA_DIR / ".api_key"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    k = secrets.token_urlsafe(32)
    p.write_text(k, encoding="utf-8")
    os.chmod(p, 0o600)
    return k
