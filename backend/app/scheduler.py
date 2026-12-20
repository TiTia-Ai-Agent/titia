"""Scheduled jobs: "every morning at 8, summarise my notes and send it to Telegram".

Schedules: 30m (once, in 30 minutes) | every 2h | 5-field cron "0 8 * * 1-5" | ISO time 2026-12-25T09:00
Each run is a fresh chat session with scheduled-run rules: nobody to ask, risky commands are denied,
and jobs cannot create more jobs. Output is saved as a file. A reply that starts with [SILENT] is not sent.
"""
import datetime as dt
import json
import re
import sys
import threading
import time
import uuid

from . import config, security, store
from .gateway import hub

_lock = threading.RLock()
_running = set()
TICK = 30


def _file():
    return config.DATA_DIR / "jobs.json"


def _load():
    p = _file()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    except (OSError, ValueError):
        return []


def _save(jobs):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(jobs, indent=1), encoding="utf-8")
    tmp.replace(_file())


def tz():
    name = store.get("scheduler.timezone") or "UTC"
    try:
        import zoneinfo
        return zoneinfo.ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return dt.timezone.utc


# ------------------------------------------------------------------ schedule parsing
UNITS = {"m": 60, "h": 3600, "d": 86400}


def _field(spec, lo, hi, names=None):
    out = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, st = part.split("/", 1)
            step = int(st)
            if step < 1:
                raise ValueError
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = int(part)
            b = hi if step > 1 else a
        if a < lo or b > hi or a > b:
            raise ValueError
        out.update(range(a, b + 1, step))
    return out


def parse_cron(expr):
    f = expr.split()
    if len(f) != 5:
        raise ValueError("a cron schedule has 5 fields: minute hour day-of-month month day-of-week")
    try:
        minute, hour = _field(f[0], 0, 59), _field(f[1], 0, 23)
        dom, month = _field(f[2], 1, 31), _field(f[3], 1, 12)
        dow = {d % 7 for d in _field(f[4], 0, 7)}
    except ValueError:
        raise ValueError(f"cannot read the cron schedule '{expr}'") from None
    return {"minute": minute, "hour": hour, "dom": dom, "month": month, "dow": dow,
            "dom_star": f[2].startswith("*"), "dow_star": f[4].startswith("*")}


def cron_next(expr, after_ts):
    c = parse_cron(expr)
    t = dt.datetime.fromtimestamp(after_ts, tz()).replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    for _ in range(366 * 24 * 60):
        dow_ok = ((t.weekday() + 1) % 7) in c["dow"]
        dom_ok = t.day in c["dom"]
        day_ok = (dom_ok or dow_ok) if (not c["dom_star"] and not c["dow_star"]) else (dom_ok and dow_ok)
        if t.month in c["month"] and day_ok and t.hour in c["hour"] and t.minute in c["minute"]:
            return t.timestamp()
        t += dt.timedelta(minutes=1)
    raise ValueError("this schedule never runs")


def parse_schedule(text, now=None):
    """Returns {"kind": once|interval|cron, "expr", "next_run", "every"}."""
    now = now or time.time()
    s = (text or "").strip()
    m = re.fullmatch(r"(?i)every\s+(\d+)\s*([mhd])", s)
    if m:
        every = int(m.group(1)) * UNITS[m.group(2).lower()]
        if every < 60:
            raise ValueError("the shortest repeat is every 1m")
        return {"kind": "interval", "expr": s.lower(), "every": every, "next_run": now + every}
    m = re.fullmatch(r"(?i)(\d+)\s*([mhd])", s)
    if m:
        return {"kind": "once", "expr": s.lower(), "next_run": now + int(m.group(1)) * UNITS[m.group(2).lower()]}
    if len(s.split()) == 5:
        return {"kind": "cron", "expr": s, "next_run": cron_next(s, now)}
    try:
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=tz())
        if d.timestamp() <= now:
            raise ValueError("that time has already passed")
        return {"kind": "once", "expr": s, "next_run": d.timestamp()}
    except ValueError as e:
        if "passed" in str(e):
            raise
    raise ValueError("schedule examples: 30m | every 2h | 0 8 * * 1-5 | 2026-12-25T09:00")


# ------------------------------------------------------------------ jobs
def list_jobs():
    with _lock:
        return _load()


def get(jid):
    return next((j for j in list_jobs() if j["id"] == jid), None)


def create(prompt, schedule, name="", deliver="local", skills=(), origin=None, uid=config.OWNER):
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("the job needs a prompt")
    why = security.injection_reason(prompt)
    if why:
        raise ValueError(why)
    if deliver not in ("local", "origin") and not re.fullmatch(r"(telegram|whatsapp):\S+", deliver):
        raise ValueError("deliver must be local, origin, telegram:CHAT_ID or whatsapp:PHONE")
    sch = parse_schedule(schedule)
    job = {"id": uuid.uuid4().hex[:8], "name": (name or prompt[:40]).strip(), "prompt": prompt, "schedule": schedule.strip(),
           "kind": sch["kind"], "every": sch.get("every"), "next_run": sch["next_run"], "enabled": True, "deliver": deliver,
           "skills": list(skills or []), "origin": origin, "uid": uid, "created": time.time(), "runs": 0,
           "last_run": None, "last_status": None, "last_output": ""}
    with _lock:
        jobs = _load()
        if len(jobs) >= 50:
            raise ValueError("too many jobs (limit 50)")
        _save(jobs + [job])
    return job


def update(jid, **fields):
    with _lock:
        jobs = _load()
        for j in jobs:
            if j["id"] == jid:
                if "schedule" in fields and fields["schedule"] and fields["schedule"] != j["schedule"]:
                    sch = parse_schedule(fields["schedule"])
                    j.update(schedule=fields["schedule"].strip(), kind=sch["kind"], every=sch.get("every"), next_run=sch["next_run"])
                if fields.get("prompt"):
                    why = security.injection_reason(fields["prompt"])
                    if why:
                        raise ValueError(why)
                    j["prompt"] = fields["prompt"].strip()
                for k in ("name", "deliver", "skills", "enabled"):
                    if k in fields and fields[k] is not None:
                        j[k] = fields[k]
                if fields.get("enabled") and j["kind"] != "once":
                    j["next_run"] = _advance(j, time.time())
                _save(jobs)
                return j
    raise ValueError("no such job")


def remove(jid):
    with _lock:
        jobs = _load()
        _save([j for j in jobs if j["id"] != jid])
        return len(jobs) > len(_load())


def _advance(job, now):
    if job["kind"] == "interval":
        return now + job["every"]
    if job["kind"] == "cron":
        return cron_next(job["schedule"], now)
    return None


# ------------------------------------------------------------------ running
def run_job(jid, force=False):
    """Run one job now (in this thread). Returns the output text."""
    from .agent import loop
    from .memory import sessions
    job = get(jid)
    if not job:
        raise ValueError("no such job")
    with _lock:
        if jid in _running:
            raise ValueError("this job is already running")
        _running.add(jid)
    started = time.time()
    status, out = "ok", ""
    try:
        sid = loop.new_session(job["uid"], "cron", )
        sessions._run(job["uid"], "UPDATE sessions SET title=? WHERE id=?", (f"Job: {job['name']}"[:60], sid), write=True)
        intro = ("You are running as a scheduled job. Nobody is here to answer questions, and risky commands will be denied. "
                 "Do the task and reply with the result only. If there is nothing worth sending, reply with exactly [SILENT].\n\n")
        if job["skills"]:
            intro += "First load these skills with skill_view: " + ", ".join(job["skills"]) + ".\n\n"
        out = loop.run_conversation(job["uid"], sid, intro + job["prompt"], "cron", cron=True) or ""
    except Exception as e:  # noqa: BLE001
        status, out = "error", f"{type(e).__name__}: {e}"
    folder = config.DATA_DIR / "cron_output" / jid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (time.strftime("%Y%m%d-%H%M%S", time.localtime(started)) + ".md")).write_text(
        f"# {job['name']}\n\nStatus: {status}\n\n{out}\n", encoding="utf-8")
    delivered = ""
    if status == "ok" and not out.strip().upper().startswith("[SILENT]") and job["deliver"] != "local":
        target = job["deliver"]
        if target == "origin":
            o = job.get("origin") or {}
            target = f"{o['platform']}:{o['chat']}" if o.get("platform") in ("telegram", "whatsapp") and o.get("chat") else "local"
        if target != "local":
            try:
                delivered = hub.send(target, f"[{job['name']}]\n{out}")
            except Exception as e:  # noqa: BLE001
                delivered = f"not delivered: {e}"
    with _lock:
        jobs = _load()
        for j in jobs:
            if j["id"] == jid:
                j.update(last_run=started, last_status=status if not delivered.startswith("not delivered") else "ok, " + delivered,
                         last_output=security.redact(out)[:500], runs=j["runs"] + 1)
                if j["kind"] == "once":
                    j["enabled"], j["next_run"] = False, None
                elif j["enabled"]:
                    j["next_run"] = _advance(j, time.time())
        _save(jobs)
        _running.discard(jid)
    return out


def tick(now=None, blocking=False):
    now = now or time.time()
    threads = []
    for j in list_jobs():
        if j["enabled"] and j["next_run"] and j["next_run"] <= now and j["id"] not in _running:
            # move next_run first so a slow job is never started twice
            with _lock:
                jobs = _load()
                for x in jobs:
                    if x["id"] == j["id"]:
                        x["next_run"] = (_advance(x, now) or now + 10**9) if x["kind"] != "once" else now + 10**9
                _save(jobs)
            t = threading.Thread(target=lambda jid=j["id"]: _safe_run(jid), daemon=True)
            t.start()
            threads.append(t)
    if blocking:
        for t in threads:
            t.join(30)
    return len(threads)


def _safe_run(jid):
    try:
        run_job(jid)
    except Exception as e:  # noqa: BLE001
        print("[scheduler]", jid, e, file=sys.stderr)


EXTRA_TICKS = []   # other modules add a function here; it is called every TICK seconds and must rate-limit itself


def start(stop):
    def loop_():
        while not stop.wait(TICK):
            if store.get("cron.enabled"):
                try:
                    tick()
                except Exception as e:  # noqa: BLE001
                    print("[scheduler]", e, file=sys.stderr)
            for fn in list(EXTRA_TICKS):
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    print("[background]", getattr(fn, "__name__", "tick"), e, file=sys.stderr)
    threading.Thread(target=loop_, daemon=True).start()
