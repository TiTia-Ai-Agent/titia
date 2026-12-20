"""Batch mode: give TiTia a list of prompts and get a list of answers.

Each prompt runs in its own fresh chat, one after another or a few at a time. It works like a scheduled job:
commands that need your approval are refused (nobody is there to say yes), and the monthly token budget still applies.
Results are saved to a file after every prompt, so a stopped or crashed batch keeps what it finished.
"""
import csv
import io
import json
import os
import threading
import time
import uuid

from . import config, governance
from .agent import llm, loop

MAX_PROMPTS = 200
MAX_PROMPT = 4000
_lock = threading.Lock()
_running = {}   # batch id -> abort Event


def _dir():
    d = config.DATA_DIR / "batches"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(bid):
    if not bid or not all(c.isalnum() or c == "-" for c in bid):
        raise ValueError("bad batch id")
    return _dir() / f"{bid}.json"


def _save(b):
    p = _path(b["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def get(bid):
    p = _path(bid)
    if not p.exists():
        raise ValueError("no such batch")
    b = json.loads(p.read_text(encoding="utf-8"))
    if b["status"] == "running" and bid not in _running:   # the server stopped while it ran
        b["status"] = "interrupted"
    return b


def list_all():
    out = []
    for f in sorted(_dir().glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            b = get(f.stem)
        except (ValueError, OSError):
            continue
        done = sum(1 for i in b["items"] if i["status"] in ("done", "error"))
        out.append({"id": b["id"], "name": b["name"], "status": b["status"], "total": len(b["items"]), "done": done,
                    "errors": sum(1 for i in b["items"] if i["status"] == "error"), "created": b["created"]})
    return out


def start(prompts, name="", workers=1, uid=config.OWNER, toolsets=None):
    if not isinstance(prompts, list):
        raise ValueError("prompts must be a list")
    prompts = [str(p).strip() for p in prompts if str(p).strip()]
    if not prompts:
        raise ValueError("give at least one prompt")
    if len(prompts) > MAX_PROMPTS:
        raise ValueError(f"at most {MAX_PROMPTS} prompts in one batch")
    if any(len(p) > MAX_PROMPT for p in prompts):
        raise ValueError(f"each prompt must be shorter than {MAX_PROMPT} characters")
    workers = max(1, min(int(workers or 1), 4))
    try:
        governance.enforce({})      # do not even start when this month's budget is used up
    except llm.ProviderError as e:
        raise ValueError(str(e)) from None
    with _lock:
        if _running:
            raise ValueError("a batch is already running. Wait for it or stop it first")
        bid = "b-" + uuid.uuid4().hex[:10]
        b = {"id": bid, "name": (name or "").strip()[:80] or f"Batch of {len(prompts)}", "status": "running", "created": time.time(),
             "finished": None, "workers": workers,
             "items": [{"n": i + 1, "prompt": p, "status": "waiting", "reply": "", "error": "", "session": "", "ms": 0}
                       for i, p in enumerate(prompts)]}
        _save(b)
        abort = threading.Event()
        _running[bid] = abort
    threading.Thread(target=_run, args=(b, abort, uid, toolsets), daemon=True, name=f"batch-{bid}").start()
    return b


def _run(b, abort, uid, toolsets):
    queue, qlock, wlock = list(b["items"]), threading.Lock(), threading.Lock()

    def work():
        while not abort.is_set():
            with qlock:
                if not queue:
                    return
                item = queue.pop(0)
            item["status"] = "running"
            t0 = time.time()
            try:
                sid = loop.new_session(uid, "batch")
                item["session"] = sid
                item["reply"] = loop.run_conversation(uid, sid, item["prompt"], "batch", cron=True, toolsets=toolsets, abort=abort)
                item["status"] = "error" if abort.is_set() and item["reply"] == "Stopped." else "done"
                if item["status"] == "error":
                    item["error"] = "stopped"
            except (llm.ProviderError, ValueError) as e:
                item["status"], item["error"] = "error", str(e)[:300]
            except Exception as e:  # noqa: BLE001 - one bad prompt must not end the batch
                item["status"], item["error"] = "error", f"{type(e).__name__}: {e}"[:300]
            item["ms"] = int((time.time() - t0) * 1000)
            with wlock:
                _save(b)

    try:
        threads = [threading.Thread(target=work, daemon=True) for _ in range(b["workers"])]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        for it in b["items"]:
            if it["status"] in ("waiting", "running"):
                it["status"] = "skipped"
        b["status"] = "stopped" if abort.is_set() else "done"
        b["finished"] = time.time()
        _save(b)
        _running.pop(b["id"], None)


def stop(bid):
    ev = _running.get(bid)
    if not ev:
        raise ValueError("that batch is not running")
    ev.set()


def wait(bid, timeout=30):
    """For tests: block until the batch is no longer running."""
    end = time.time() + timeout
    while bid in _running and time.time() < end:
        time.sleep(0.02)


def remove(bid):
    if bid in _running:
        raise ValueError("stop the batch before deleting it")
    p = _path(bid)
    if not p.exists():
        raise ValueError("no such batch")
    p.unlink()


def export(bid, fmt="jsonl"):
    b = get(bid)
    if fmt == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["n", "status", "prompt", "reply", "error"])
        for i in b["items"]:
            w.writerow([i["n"], i["status"], _cell(i["prompt"]), _cell(i["reply"]), _cell(i["error"])])
        return out.getvalue(), "text/csv"
    return "\n".join(json.dumps({k: i[k] for k in ("n", "status", "prompt", "reply", "error")}, ensure_ascii=False) for i in b["items"]) + "\n", "application/x-ndjson"


def _cell(s):
    s = str(s)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s   # a spreadsheet must not run a reply as a formula
