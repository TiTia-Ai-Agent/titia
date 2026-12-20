"""Starts, stops and restarts the chat channels from the saved settings (so the dashboard can turn them on and off)."""
import threading
import time

from .. import store
from . import hub

telegram = None
whatsapp = None
_stop = None
_lock = threading.Lock()
SUPERVISOR_MIN, SUPERVISOR_MAX = 30, 600
_poll = {"thread": None, "restarts": 0, "last_error": "", "delay": SUPERVISOR_MIN, "next_at": 0.0}   # the watch over Telegram polling


def _poll_thread(tg, stop):
    """Runs the polling loop. If it dies from an unexpected error the error is kept and the supervisor starts it again."""
    try:
        tg.poll_forever(stop)
    except Exception as e:  # noqa: BLE001
        _poll["last_error"] = f"{type(e).__name__}: {e}"[:200]


def _launch_poll(tg, stop):
    th = threading.Thread(target=_poll_thread, args=(tg, stop), daemon=True, name="telegram-poll")
    _poll["thread"] = th
    th.start()


def supervise(now=None):
    """Called every half minute. Restarts a dead Telegram polling thread, waiting longer after each failure (30 s up to 10 min)."""
    now = now or time.time()
    with _lock:
        th = _poll["thread"]
        if telegram is None or _stop is None or _stop.is_set() or th is None or th.is_alive():
            if th is not None and th.is_alive() and _poll["delay"] > SUPERVISOR_MIN and now - _poll["next_at"] > 600:
                _poll["delay"] = SUPERVISOR_MIN    # it has been healthy for a while
            return False
        if now < _poll["next_at"]:
            return False
        _poll["restarts"] += 1
        _poll["next_at"] = now + _poll["delay"]
        _poll["delay"] = min(_poll["delay"] * 2, SUPERVISOR_MAX)
        _launch_poll(telegram, _stop)
        return True


def start():
    """(Re)start channels. Safe to call again after settings change."""
    global telegram, whatsapp, _stop
    from .telegram import Telegram
    from .whatsapp import WhatsApp
    with _lock:
        if _stop:
            _stop.set()
        hub.unregister("telegram")
        hub.unregister("whatsapp")
        telegram = whatsapp = None
        _poll.update(thread=None, restarts=0, last_error="", delay=SUPERVISOR_MIN, next_at=0.0)
        _stop = threading.Event()
        token = store.secret("TELEGRAM_BOT_TOKEN")
        if token and store.get("channels.telegram.enabled"):
            telegram = Telegram(token)
            if not store.secret("TELEGRAM_WEBHOOK_SECRET"):  # no webhook secret -> long polling, no public URL needed
                _launch_poll(telegram, _stop)
        if store.secret("WHATSAPP_TOKEN") and store.get("channels.whatsapp.enabled"):
            whatsapp = WhatsApp()


def stop():
    global _stop
    with _lock:
        if _stop:
            _stop.set()


def status():
    from . import pairing
    tg_tok, wa_tok = bool(store.secret("TELEGRAM_BOT_TOKEN")), bool(store.secret("WHATSAPP_TOKEN"))
    return {
        "telegram": {"enabled": bool(store.get("channels.telegram.enabled")), "has_token": tg_tok, "running": telegram is not None,
                     "mode": "webhook" if store.secret("TELEGRAM_WEBHOOK_SECRET") else "polling",
                     "alive": bool(_poll["thread"] and _poll["thread"].is_alive()), "restarts": _poll["restarts"], "last_error": _poll["last_error"],
                     "pairing": bool(store.get("channels.telegram.pairing")),
                     "allowed": sorted(pairing.configured_allowed("telegram"))},
        "whatsapp": {"enabled": bool(store.get("channels.whatsapp.enabled")), "has_token": wa_tok, "running": whatsapp is not None,
                     "phone_number_id": store.get("channels.whatsapp.phone_number_id") or "",
                     "has_verify_token": bool(store.secret("WHATSAPP_VERIFY_TOKEN")), "has_app_secret": bool(store.secret("WHATSAPP_APP_SECRET")),
                     "pairing": bool(store.get("channels.whatsapp.pairing")),
                     "allowed": sorted(pairing.configured_allowed("whatsapp")), "webhook_path": "/webhooks/whatsapp"},
        "pairing": pairing.overview(),
    }
