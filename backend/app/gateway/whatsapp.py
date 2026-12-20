"""WhatsApp Cloud API (Meta) adapter. Needs a public HTTPS URL for the webhook: /webhooks/whatsapp.

Setup in Meta's dashboard: create an app, add WhatsApp, copy the permanent access token and the phone number ID.
Environment: WHATSAPP_TOKEN, WHATSAPP_VERIFY_TOKEN (any text you choose, the same one you type in Meta), WHATSAPP_APP_SECRET.
Every incoming request must carry a valid X-Hub-Signature-256; anything else is rejected.
"""
import hashlib
import hmac
import json
import urllib.request

from .. import config, store
from . import hub
from .base import Channel, log

PLATFORM = "whatsapp"
GRAPH = "https://graph.facebook.com/v21.0"


class WhatsApp(Channel):
    platform = PLATFORM

    def __init__(self, uid=config.OWNER, allowed=(), call=None):
        super().__init__(uid, allowed)
        self.call = call or self._http  # tests replace this
        self.seen = []  # recent message ids: Meta may deliver the same message twice
        hub.register(PLATFORM, self.send)

    @property
    def token(self):
        return store.secret("WHATSAPP_TOKEN")

    def _http(self, path, body):
        req = urllib.request.Request(f"{GRAPH}/{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - fixed https host
            return json.loads(r.read())

    def send(self, to, text):
        pid = store.get("channels.whatsapp.phone_number_id")
        if not pid:
            raise ValueError("set the WhatsApp phone number ID in Channels first")
        for i in range(0, max(len(text), 1), 3800):
            self.call(f"{pid}/messages", {"messaging_product": "whatsapp", "to": to, "type": "text",
                                          "text": {"body": text[i:i + 3800] or "(empty)"}})

    # --- webhook ---
    @staticmethod
    def verify(query):
        """GET /webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=..&hub.challenge=.. -> challenge or None"""
        want = store.secret("WHATSAPP_VERIFY_TOKEN")
        if want and query.get("hub.mode") == "subscribe" and hmac.compare_digest(query.get("hub.verify_token", ""), want):
            return query.get("hub.challenge", "")
        return None

    @staticmethod
    def signature_ok(raw, header):
        secret = store.secret("WHATSAPP_APP_SECRET")
        if not secret or not header.startswith("sha256="):
            return False
        want = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(want, header[7:])

    def handle_webhook(self, payload):
        """Returns how many text messages were accepted for processing."""
        n = 0
        for entry in payload.get("entry", []):
            for ch in entry.get("changes", []):
                v = ch.get("value", {})
                names = {c.get("wa_id"): (c.get("profile") or {}).get("name", "") for c in v.get("contacts", [])}
                for m in v.get("messages", []):
                    if m.get("type") != "text" or m.get("id") in self.seen:
                        continue
                    self.seen = (self.seen + [m.get("id")])[-200:]
                    n += 1
                    sender = m["from"]
                    self.handle_text(sender, sender, m["text"]["body"], name=names.get(sender, ""))
        return n
