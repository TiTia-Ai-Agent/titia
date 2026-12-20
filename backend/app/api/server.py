"""HTTP server (standard library only): the web app files, REST + Server-Sent Events, the OpenAI-compatible API,
and the Telegram / WhatsApp webhooks. Routes live in routes.py."""
import json
import mimetypes
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import config
from ..gateway import manager
from . import auth, routes, routes_v4, state  # noqa: F401 - routes_v4 registers more routes

OWNER = config.OWNER
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".webmanifest": "application/manifest+json", ".ttf": "font/ttf", ".png": "image/png",
         ".json": "application/json"}
STATIC_OK = re.compile(r"^[A-Za-z0-9_\-./]+$")
SECURITY = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Cache-Control": "no-store"}


class App:
    key = ""
    started = 0.0

    @property
    def telegram(self):  # kept for older callers
        return manager.telegram


class Handler(BaseHTTPRequestHandler):
    server_version = "TiTiaAgent/" + config.VERSION

    def log_message(self, fmt, *args):
        line = fmt % args
        if " 200 " not in line and " 304 " not in line:
            state.log("http", line)
        if config.env("AGENT_HTTP_LOG"):
            sys.stderr.write("[http] " + line + "\n")

    # ---------- helpers used by routes ----------
    def send_json(self, code, body, extra=None):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in {**SECURITY, **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_bytes(self, code, data, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in {**SECURITY, **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def err(self, code, msg):
        self.send_json(code, {"error": msg})

    def raw_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("request too large")
        return self.rfile.read(n) if n else b""

    def body(self):
        raw = self.raw_body()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise ValueError("the request body is not valid JSON") from None
        if not isinstance(data, dict):
            raise ValueError("the request body must be a JSON object")
        return data

    def sse_start(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self._wlock = threading.Lock()
        self.gone = threading.Event()

    def sse(self, event, data, raw=False):
        """Write one event. Safe to call from several threads. Sets self.gone if the client left."""
        if getattr(self, "gone", None) is not None and self.gone.is_set():
            return False
        payload = data if raw else json.dumps(data, ensure_ascii=False)
        msg = (f"event: {event}\n" if event else "") + f"data: {payload}\n\n"
        try:
            with self._wlock:
                self.wfile.write(msg.encode())
                self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.gone.set()
            return False

    def client_ip(self):
        ip = self.client_address[0]
        if config.TRUST_PROXY and ip in ("127.0.0.1", "::1"):          # only believe the header when it comes from our own proxy
            fwd = [x.strip() for x in self.headers.get("X-Forwarded-For", "").split(",") if x.strip()]
            if fwd:
                return fwd[-1]                                           # the proxy appends the real address last
        return ip

    def token(self):
        got = self.headers.get("Authorization", "")
        return got[7:].strip() if got.startswith("Bearer ") else self.headers.get("x-api-key", "").strip()

    # ---------- routing ----------
    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = lambda self: self._route(self.command)  # noqa: E731

    def _route(self, method):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if method == "GET" and not path.startswith(("/v1/", "/api/", "/webhooks/")) and path != "/health/detailed":
                if path == "/health":
                    return self.send_json(200, {"status": "ok"})
                return self._static(path)
            if path.startswith("/hooks/") and method == "POST":
                return routes_v4.inbound_hook(self, path[len("/hooks/"):])
            if path == "/webhooks/telegram" and method == "POST":
                return routes.telegram_webhook(self)
            if path == "/webhooks/whatsapp":
                return routes.whatsapp_webhook(self, method, query)
            if not (path.startswith(("/v1/", "/api/")) or path == "/health/detailed"):
                return self.err(404, "not found")
            if path == "/api/login" and method == "POST":
                return routes.login(self)
            scope = auth.check(self.token(), App.key, self.client_ip())
            if scope == "limited":
                return self.err(429, "too many wrong keys; wait a minute")
            if not scope:
                return self.err(401, "missing or wrong API key")
            return routes.dispatch(self, method, path, query, scope)
        except ValueError as e:
            self.err(400, str(e))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            state.log("error", f"{method} {path}: {e!r}")
            sys.stderr.write(f"[http] error: {e!r}\n")
            try:
                self.err(500, "server error")
            except OSError:
                pass

    def _static(self, path):
        name = "index.html" if path == "/" else path.lstrip("/")
        if not STATIC_OK.match(name) or ".." in name:
            return self.err(404, "not found")
        p = (config.WEB_DIR / name).resolve()
        if config.WEB_DIR.resolve() not in p.parents or not p.is_file():
            return self.err(404, "not found")
        ctype = TYPES.get(p.suffix) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        self.send_bytes(200, p.read_bytes(), ctype)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server():
    import time
    App.key = config.api_key()
    App.started = time.time()
    return Server((config.HOST, config.PORT), Handler)
