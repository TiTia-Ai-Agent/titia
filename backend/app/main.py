"""Starts the API server, the channels (Telegram, WhatsApp), the scheduler and the MCP servers."""
import sys
import threading

from . import background, config, hooks, mcp, scheduler
from .api import accounts, server
from .gateway import manager
from .memory import files
from .models import router
from .tools import system


def main():
    files.user_dir(config.OWNER)
    router.bootstrap_from_env()
    httpd = server.make_server()
    stop = threading.Event()
    manager.start()
    background.install()
    hooks.emit("gateway:startup", config.OWNER, "", port=config.PORT)
    scheduler.start(stop)
    threading.Thread(target=mcp.reload, daemon=True).start()
    url = f"http://{config.HOST}:{config.PORT}"
    r = router.get_router()
    print(f"\n{config.AGENT_NAME} is running at {url}", file=sys.stderr)
    print("Model    :", f"{r.model}" if r else "none set up yet: demo mode. Open the Models page to add one.", file=sys.stderr)
    print(f"Data     : {config.DATA_DIR}", file=sys.stderr)
    if config.AUTH_OFF:
        print("WARNING  : AGENT_AUTH=off. Use only on your own computer.", file=sys.stderr)
    else:
        # Started by hand in a terminal: make the admin account now and show it once. (The installer does this for a service.)
        made = accounts.ensure() if sys.stderr.isatty() else None
        if made:
            print(f"Sign in  : user  {made[0]}   password  {made[1]}   (shown once; `titia password` makes a new one)", file=sys.stderr)
        elif accounts.exists():
            print(f"Sign in  : user  {accounts.username()}   (password: run `titia password` to get a new one)", file=sys.stderr)
        print(f"API key  : {server.App.key}   (also works on the login screen)", file=sys.stderr)
    print("Channels :", ", ".join(k for k, v in manager.status().items() if k in ("telegram", "whatsapp") and v["running"]) or "none on", "\n", file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        manager.stop()
        mcp.shutdown()
        system.stop_all_background()
        httpd.server_close()
