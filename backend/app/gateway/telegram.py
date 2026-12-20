"""Telegram adapter. Long polling by default (no public URL needed); webhook mode is served by api/server.py.

Default deny: people must be in the allowed list or be approved through pairing (see pairing.py).
"""
import json
import threading
import time
import urllib.error
import urllib.request

from .. import config
from . import hub
from .base import Channel, log

PLATFORM = "telegram"


class Telegram(Channel):
    platform = PLATFORM

    def __init__(self, token, allowed=(), uid=config.OWNER, call=None):
        super().__init__(uid, allowed)
        self.token = token
        self.call = call or self._http  # tests replace this
        self.allowed = set(map(str, allowed))
        hub.register(PLATFORM, self.send)

    def _http(self, method, params=None, timeout=40):
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=json.dumps(params or {}).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https host
            return json.loads(r.read())

    def send(self, chat, text):
        for i in range(0, max(len(text), 1), 4000):  # Telegram limit is 4096 characters
            self.call("sendMessage", {"chat_id": chat, "text": text[i:i + 4000] or "(empty)"})

    def typing(self, chat):
        try:
            self.call("sendChatAction", {"chat_id": chat, "action": "typing"})
        except Exception:  # noqa: BLE001
            pass

    def handle_update(self, update):
        msg = update.get("message") or update.get("edited_message")
        if not msg or not msg.get("text"):
            return  # voice, photos, etc. come in a later phase
        who = msg["from"]
        self.handle_text(who["id"], msg["chat"]["id"], msg["text"], name=who.get("first_name") or who.get("username") or "")

    def poll_forever(self, stop):
        try:
            self.call("deleteWebhook", {})  # polling and webhooks cannot be used together
        except Exception as e:  # noqa: BLE001
            log(PLATFORM, "deleteWebhook failed:", e)
        offset = None
        log(PLATFORM, "polling started")
        while not stop.is_set():
            try:
                params = {"timeout": 25, "allowed_updates": ["message"]}
                if offset is not None:
                    params["offset"] = offset
                res = self.call("getUpdates", params)
                for u in res.get("result", []):
                    offset = u["update_id"] + 1
                    threading.Thread(target=self._safe, args=(u,), daemon=True).start()
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                log(PLATFORM, "network problem, retrying:", e)
                time.sleep(5)
        hub.unregister(PLATFORM)

    def _safe(self, update):
        try:
            self.handle_update(update)
        except Exception as e:  # noqa: BLE001
            log(PLATFORM, "error while handling an update:", e)
