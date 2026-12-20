"""Shared runtime state for the API: running chats, background runs, and a log ring buffer."""
import collections
import json
import threading
import time
import uuid

ACTIVE = {}  # session id -> abort Event
RUNS = {}  # run id -> dict
_lock = threading.Lock()
LOGS = collections.deque(maxlen=500)


def log(level, msg):
    LOGS.append({"ts": time.time(), "level": level, "msg": str(msg)[:400]})


def start_chat(sid):
    ev = threading.Event()
    with _lock:
        ACTIVE[sid] = ev
    return ev


def end_chat(sid, ev):
    with _lock:
        if ACTIVE.get(sid) is ev:
            del ACTIVE[sid]


def stop_chat(sid):
    with _lock:
        ev = ACTIVE.get(sid)
    if ev:
        ev.set()
    return bool(ev)


class Run:
    """A chat turn running in the background; events are kept so a client can attach late."""

    def __init__(self, sid):
        self.id = "run_" + uuid.uuid4().hex[:10]
        self.sid, self.status, self.events, self.final, self.created = sid, "running", [], "", time.time()
        self.cond = threading.Condition()
        self.abort = threading.Event()

    def emit(self, ev, data):
        with self.cond:
            self.events.append({"event": ev, "data": data})
            self.cond.notify_all()

    def finish(self, status, final):
        with self.cond:
            self.status, self.final = status, final
            self.events.append({"event": "done", "data": {"status": status}})
            self.cond.notify_all()

    def public(self):
        return {"id": self.id, "session_id": self.sid, "status": self.status, "final": self.final, "created": self.created}


def new_run(sid):
    r = Run(sid)
    with _lock:
        for k in [k for k, v in RUNS.items() if v.status != "running" and time.time() - v.created > 3600]:
            del RUNS[k]
        RUNS[r.id] = r
    return r
