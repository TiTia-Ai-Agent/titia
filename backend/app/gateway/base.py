"""Shared behaviour of chat channels (Telegram, WhatsApp): who may talk, slash commands, approval replies,
one conversation per chat, and /stop."""
import json
import sys
import threading

from .. import approvals, config, store
from ..agent import loop
from ..api import state
from ..memory import files
from . import commands, pairing

YES = {"yes", "y", "approve", "ok", "okay", "yep", "1"}
NO = {"no", "n", "deny", "stop", "cancel", "0"}
ALWAYS = {"always", "yes always"}


def log(platform, *a):
    msg = " ".join(str(x) for x in a)
    print(f"[{platform}]", msg, file=sys.stderr, flush=True)
    state.log("info", f"[{platform}] {msg}")


class Channel:
    platform = "channel"

    def __init__(self, uid=config.OWNER, allowed=()):
        self.uid, self.extra_allowed = uid, set(map(str, allowed))
        self.state_file = files.user_dir(uid) / f"{self.platform}_sessions.json"
        self.awaiting = {}  # chat -> approval id
        self._lock = threading.Lock()

    # subclasses implement these
    def send(self, chat, text):
        raise NotImplementedError

    def typing(self, chat):
        pass

    # chat id -> session id
    def _sessions(self):
        return json.loads(self.state_file.read_text()) if self.state_file.exists() else {}

    def _session_for(self, chat):
        with self._lock:
            data = self._sessions()
            if chat not in data:
                data[chat] = loop.new_session(self.uid, self.platform)
                self.state_file.write_text(json.dumps(data))
            return data[chat]

    def _set_session(self, chat, sid):
        with self._lock:
            data = self._sessions()
            data[chat] = sid
            self.state_file.write_text(json.dumps(data))

    def handle_text(self, user, chat, text, name=""):
        user, chat, text = str(user), str(chat), (text or "").strip()
        if not text:
            return
        if not pairing.is_allowed(self.platform, user, self.extra_allowed):
            return self._stranger(user, chat, name)
        low = text.lower()
        aid = self.awaiting.get(chat)
        if aid and (low in YES or low in NO or low in ALWAYS):
            self.awaiting.pop(chat, None)
            ok = approvals.resolve(aid, low not in NO, remember=low in ALWAYS)
            return self.send(chat, ("Approved." if low not in NO else "Denied.") if ok else "That request is no longer waiting.")
        sid = self._sessions().get(chat)
        if low in ("/stop", "stop") and sid:
            return self.send(chat, "Stopping." if state.stop_chat(sid) else "Nothing is running.")
        res = commands.handle(self.uid, text, self.platform, sid=sid)
        if res:
            if res.new_sid:
                self._set_session(chat, res.new_sid)
            if res.reply:
                self.send(chat, res.reply)
            if not res.run:
                return
            text = res.run
        sid = self._session_for(chat)
        self.typing(chat)
        abort = state.start_chat(sid)

        def emit(ev, data):
            if ev == "approval":
                self.awaiting[chat] = data["id"]
                self.send(chat, f"I want to run this {data['kind']}:\n\n{data['detail']}\n\nWhy I am asking: {data['reason']}.\n"
                                f"Reply yes, no, or always (always = allow this exact command from now on).")
        try:
            final = loop.run_conversation(self.uid, sid, text, self.platform, emit=emit, abort=abort)
        finally:
            state.end_chat(sid, abort)
            self.awaiting.pop(chat, None)
        self.send(chat, final or "(no answer)")

    def _stranger(self, user, chat, name):
        if not store.get(f"channels.{self.platform}.pairing"):
            return log(self.platform, "ignored a message from", user, "(not allowed; pairing is off)")
        kind, val = pairing.request(self.platform, user, name)
        if kind == "code":
            log(self.platform, "pairing code created for", user)
            return self.send(chat, f"Hi. I only talk to people my owner has approved. Give this code to the owner: {val}\n"
                                   f"(It works for one hour. They approve it in the dashboard under Channels.)")
        if kind == "wait":
            return self.send(chat, f"Please wait about {max(1, val // 60)} minutes before asking for a new code.")
        if kind == "full":
            return log(self.platform, "too many pairing requests waiting; ignored", user)
