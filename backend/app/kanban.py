"""The board: a shared to-do board that your profiles work through on their own.

Columns:  triage (needs an owner) > todo (waiting for other cards) > ready > running > review / blocked > done > archived
A card can wait for other cards (parents). When all its parents are done it moves from todo to ready by itself.
A dispatcher looks at the board every minute, hands each ready card to the profile it is assigned to, and watches the work:
 - the worker finishes with kanban_complete, or asks for help with kanban_block;
 - if the worker stops without doing either, the card goes to review with what it said;
 - a card whose worker vanished is put back after 15 minutes; after 3 failed tries it is blocked, so nothing loops forever.
"""
import json
import sqlite3
import threading
import time
from contextlib import closing

from . import config, governance, hooks, profiles, store
from .tools.registry import tool

STATUSES = ("triage", "todo", "ready", "running", "blocked", "review", "done", "archived")
CLAIM_TTL = 15 * 60
_lock = threading.RLock()
_workers = {}            # task id -> thread
_last_tick = 0.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, body TEXT, status TEXT, assignee TEXT,
  priority INTEGER DEFAULT 0, created REAL, updated REAL, claimed_at REAL, attempts INTEGER DEFAULT 0, result TEXT,
  created_by TEXT, session_id TEXT);
CREATE TABLE IF NOT EXISTS links(parent INTEGER, child INTEGER, PRIMARY KEY(parent, child));
CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY AUTOINCREMENT, task INTEGER, author TEXT, body TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, task INTEGER, ts REAL, kind TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status);
"""


def _con():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "kanban.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _event(con, tid, kind, detail=""):
    con.execute("INSERT INTO events(task,ts,kind,detail) VALUES(?,?,?,?)", (tid, time.time(), kind, str(detail)[:300]))


def _row(r):
    return dict(r) if r else None


# ====================================================================== reading
def get(tid):
    with closing(_con()) as con:
        t = _row(con.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
        if not t:
            raise ValueError("no such card")
        t["parents"] = [r[0] for r in con.execute("SELECT parent FROM links WHERE child=?", (tid,))]
        t["children"] = [r[0] for r in con.execute("SELECT child FROM links WHERE parent=?", (tid,))]
        t["comments"] = [dict(r) for r in con.execute("SELECT author,body,ts FROM comments WHERE task=? ORDER BY id", (tid,))]
        t["events"] = [dict(r) for r in con.execute("SELECT ts,kind,detail FROM events WHERE task=? ORDER BY id DESC LIMIT 20", (tid,))]
    return t


def list_cards(status=None, assignee=None, include_archived=False):
    q, args = "SELECT * FROM tasks WHERE 1=1", []
    if status:
        q += " AND status=?"
        args.append(status)
    elif not include_archived:
        q += " AND status!='archived'"
    if assignee is not None:
        q += " AND assignee=?"
        args.append(assignee)
    with closing(_con()) as con:
        rows = [dict(r) for r in con.execute(q + " ORDER BY priority DESC, id", args)]
        for t in rows:
            t["parents"] = [r[0] for r in con.execute("SELECT parent FROM links WHERE child=?", (t["id"],))]
    return rows


def stats():
    with closing(_con()) as con:
        counts = {s: 0 for s in STATUSES}
        for r in con.execute("SELECT status, COUNT(*) n FROM tasks GROUP BY status"):
            counts[r["status"]] = r["n"]
    return {"counts": counts, "workers": len(_workers), "max_workers": int(store.get("kanban.max_workers") or 2),
            "enabled": bool(store.get("kanban.enabled", True))}


# ====================================================================== changing
def _all_done(con, parents):
    if not parents:
        return True
    q = ",".join("?" * len(parents))
    return con.execute(f"SELECT COUNT(*) FROM tasks WHERE id IN ({q}) AND status='done'", parents).fetchone()[0] == len(parents)


def create(title, body="", assignee="", parents=(), priority=0, created_by="you"):
    title = (title or "").strip()
    if not title or len(title) > 200:
        raise ValueError("a card needs a title of up to 200 characters")
    if len(body or "") > 8000:
        raise ValueError("the description is too long (8000 characters at most)")
    if assignee and not profiles.get(assignee):
        raise ValueError(f"there is no profile named {assignee}")
    parents = [int(p) for p in parents or []]
    with _lock, closing(_con()) as con:
        for p in parents:
            if not con.execute("SELECT 1 FROM tasks WHERE id=?", (p,)).fetchone():
                raise ValueError(f"card {p} does not exist")
        status = "triage" if not assignee else ("ready" if _all_done(con, parents) else "todo")
        now = time.time()
        cur = con.execute("INSERT INTO tasks(title,body,status,assignee,priority,created,updated,created_by) VALUES(?,?,?,?,?,?,?,?)",
                          (title, body or "", status, assignee or "", int(priority or 0), now, now, created_by))
        tid = cur.lastrowid
        for p in parents:
            con.execute("INSERT OR IGNORE INTO links(parent,child) VALUES(?,?)", (p, tid))
        _event(con, tid, "created", f"by {created_by}")
        con.commit()
    governance.log("kanban", actor=created_by, action="create", card=tid, title=title)
    return get(tid)


def update(tid, **f):
    allowed = {"title", "body", "priority"}
    sets, args = [], []
    for k, v in f.items():
        if k in allowed and v is not None:
            sets.append(f"{k}=?")
            args.append(str(v)[:8000] if k != "priority" else int(v))
    with _lock, closing(_con()) as con:
        get(tid)
        if "assignee" in f and f["assignee"] is not None:
            a = f["assignee"]
            if a and not profiles.get(a):
                raise ValueError(f"there is no profile named {a}")
            sets.append("assignee=?")
            args.append(a)
            cur = con.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0]
            if cur == "triage" and a:
                sets.append("status=?")
                parents = [r[0] for r in con.execute("SELECT parent FROM links WHERE child=?", (tid,))]
                args.append("ready" if _all_done(con, parents) else "todo")
        if sets:
            con.execute(f"UPDATE tasks SET {','.join(sets)}, updated=? WHERE id=?", (*args, time.time(), tid))
            _event(con, tid, "edited", ",".join(f.keys()))
            con.commit()
    return get(tid)


def move(tid, status, who="you"):
    if status not in STATUSES:
        raise ValueError("unknown column")
    with _lock, closing(_con()) as con:
        t = get(tid)
        if status == "running":
            raise ValueError("only the dispatcher moves a card to running")
        if status == "ready" and not t["assignee"]:
            raise ValueError("give the card to a profile first")
        con.execute("UPDATE tasks SET status=?, updated=?, claimed_at=NULL WHERE id=?", (status, time.time(), tid))
        if status in ("ready", "todo"):
            con.execute("UPDATE tasks SET attempts=0 WHERE id=?", (tid,))
        _event(con, tid, "moved", f"{t['status']} -> {status} by {who}")
        con.commit()
    if status == "done":
        _promote_children(tid)
    return get(tid)


def comment(tid, author, body):
    body = (body or "").strip()
    if not body:
        raise ValueError("the comment is empty")
    with closing(_con()) as con:
        get(tid)
        con.execute("INSERT INTO comments(task,author,body,ts) VALUES(?,?,?,?)", (tid, author, body[:4000], time.time()))
        con.execute("UPDATE tasks SET updated=? WHERE id=?", (time.time(), tid))
        con.commit()
    return get(tid)


def delete(tid):
    with _lock, closing(_con()) as con:
        get(tid)
        if tid in _workers:
            raise ValueError("a worker is on this card right now; wait or move it first")
        for tbl, col in (("links", "parent"), ("links", "child"), ("comments", "task"), ("events", "task")):
            con.execute(f"DELETE FROM {tbl} WHERE {col}=?", (tid,))
        con.execute("DELETE FROM tasks WHERE id=?", (tid,))
        con.commit()


def _promote_children(tid):
    with _lock, closing(_con()) as con:
        for (child,) in con.execute("SELECT child FROM links WHERE parent=?", (tid,)).fetchall():
            row = con.execute("SELECT status, assignee FROM tasks WHERE id=?", (child,)).fetchone()
            parents = [r[0] for r in con.execute("SELECT parent FROM links WHERE child=?", (child,))]
            if row and row["status"] == "todo" and row["assignee"] and _all_done(con, parents):
                con.execute("UPDATE tasks SET status='ready', updated=? WHERE id=?", (time.time(), child))
                _event(con, child, "promoted", "all parents are done")
        con.commit()


def finish(tid, result, who):
    with _lock, closing(_con()) as con:
        t = get(tid)
        con.execute("UPDATE tasks SET status='done', result=?, updated=?, claimed_at=NULL WHERE id=?", (str(result)[:8000], time.time(), tid))
        _event(con, tid, "done", f"by {who}")
        con.commit()
    _promote_children(tid)
    governance.log("kanban", actor=who, action="done", card=tid)
    hooks.emit("kanban:done", config.OWNER, "", card=tid, title=t["title"], result=str(result)[:300])
    _notify(f"Card #{tid} is done: {t['title']}\n{str(result)[:600]}")


def block(tid, reason, who):
    with _lock, closing(_con()) as con:
        t = get(tid)
        con.execute("UPDATE tasks SET status='blocked', updated=?, claimed_at=NULL WHERE id=?", (time.time(), tid))
        con.execute("INSERT INTO comments(task,author,body,ts) VALUES(?,?,?,?)", (tid, who, "Blocked: " + str(reason)[:1000], time.time()))
        _event(con, tid, "blocked", reason)
        con.commit()
    governance.log("kanban", actor=who, action="blocked", card=tid)
    hooks.emit("kanban:blocked", config.OWNER, "", card=tid, title=t["title"], reason=str(reason)[:300])
    _notify(f"Card #{tid} needs you: {t['title']}\n{str(reason)[:600]}")


def _notify(text):
    target = store.get("kanban.notify") or ""
    if target:
        try:
            from .gateway import hub
            hub.send(target, text[:3500])
        except Exception:  # noqa: BLE001
            pass


# ====================================================================== the dispatcher
def _touch(tid):
    with closing(_con()) as con:
        con.execute("UPDATE tasks SET claimed_at=? WHERE id=? AND status='running'", (time.time(), tid))
        con.commit()


def _requeue(tid, why):
    """A try failed. Put it back, or block it after too many tries."""
    limit = int(store.get("kanban.max_retries") or 3)
    with _lock, closing(_con()) as con:
        n = (con.execute("SELECT attempts FROM tasks WHERE id=?", (tid,)).fetchone() or [0])[0]
        if n >= limit:
            con.execute("UPDATE tasks SET status='blocked', claimed_at=NULL, updated=? WHERE id=?", (time.time(), tid))
            con.execute("INSERT INTO comments(task,author,body,ts) VALUES(?,?,?,?)", (tid, "board", f"Gave up after {n} tries. Last problem: {why}", time.time()))
            _event(con, tid, "blocked", "too many failed tries")
        else:
            con.execute("UPDATE tasks SET status='ready', claimed_at=NULL, updated=? WHERE id=?", (time.time(), tid))
            _event(con, tid, "retry", why)
        con.commit()


def _prompt(t):
    parents = []
    for pid in t["parents"]:
        p = get(pid)
        parents.append(f"- Card #{pid} \"{p['title']}\" finished with: {(p['result'] or '(no result saved)')[:1500]}")
    notes = "\n".join(f"- {c['author']}: {c['body']}" for c in t["comments"][-8:]) or "(none)"
    return (f"You are working on card #{t['id']} on the team board.\nTitle: {t['title']}\n\nWhat is needed:\n{t['body'] or '(see the title)'}\n\n"
            f"Work from earlier cards:\n{chr(10).join(parents) or '(none)'}\n\nComments so far:\n{notes}\n\n"
            "Do the work with your tools. When it is finished, call kanban_complete with a short report of what you did and found. "
            "If you cannot go on (you need a decision, access, or information only a person has), call kanban_block and say exactly what you need. "
            "Nobody can answer questions while you work, so do not ask them.")


def _work(tid):
    from .agent import loop
    try:
        t = get(tid)
        prof = profiles.get(t["assignee"])
        if not prof:
            return _requeue(tid, "the assigned profile no longer exists")
        uid = profiles.uid_of(prof["name"])
        sid = loop.new_session(uid, "kanban")
        with closing(_con()) as con:
            con.execute("UPDATE tasks SET session_id=? WHERE id=?", (sid, tid))
            con.commit()
        last = [0.0]

        def emit(ev, data):
            if time.time() - last[0] > 10:
                last[0] = time.time()
                _touch(tid)
        final = loop.run_conversation(uid, sid, _prompt(t), "kanban", emit=emit, cron=True, max_steps=40,
                                      toolsets=set(prof["toolsets"]) | {"kanban"}, extra={"task_id": tid, "profile": prof["name"]})
        now = get(tid)
        if now["status"] == "running":      # it stopped without calling complete or block: a person should look
            with _lock, closing(_con()) as con:
                con.execute("UPDATE tasks SET status='review', result=?, updated=?, claimed_at=NULL WHERE id=?", ((final or "")[:8000], time.time(), tid))
                _event(con, tid, "review", "the worker stopped without finishing the card")
                con.commit()
            _notify(f"Card #{tid} is ready for your review: {t['title']}")
    except Exception as e:  # noqa: BLE001
        _requeue(tid, f"{type(e).__name__}: {e}")
    finally:
        with _lock:
            _workers.pop(tid, None)


def tick(force=False):
    """Run about once a minute. Reclaims lost cards, then starts workers for ready cards."""
    global _last_tick
    if not store.get("kanban.enabled", True):
        return 0
    now = time.time()
    if not force and now - _last_tick < 60:
        return 0
    _last_tick = now
    started = 0
    with _lock, closing(_con()) as con:
        for r in con.execute("SELECT id, claimed_at FROM tasks WHERE status='running'").fetchall():
            if r["id"] not in _workers and (r["claimed_at"] or 0) < now - (0 if force else CLAIM_TTL):
                _requeue(r["id"], "its worker disappeared")
        room = int(store.get("kanban.max_workers") or 2) - len(_workers)
        for r in con.execute("SELECT id FROM tasks WHERE status='ready' AND assignee!='' ORDER BY priority DESC, id").fetchall():
            if room <= 0:
                break
            cur = con.execute("UPDATE tasks SET status='running', claimed_at=?, attempts=attempts+1, updated=? WHERE id=? AND status='ready'",
                              (now, now, r["id"]))
            con.commit()
            if cur.rowcount:
                _event(con, r["id"], "claimed", "")
                con.commit()
                th = threading.Thread(target=_work, args=(r["id"],), daemon=True)
                _workers[r["id"]] = th
                th.start()
                room -= 1
                started += 1
    return started


def wait_idle(timeout=20):
    end = time.time() + timeout
    while _workers and time.time() < end:
        time.sleep(0.05)
    return not _workers


# ====================================================================== tools (the "kanban" toolset)
def _mine(ctx):
    tid = ctx.extra.get("task_id")
    if not tid:
        raise ValueError("this tool is only for a worker that was handed a card")
    return int(tid)


@tool("kanban_show", "Show your current card (when you are working a card), or list the cards on the board.",
      {"card": {"type": "integer"}}, toolset="kanban")
def kanban_show(ctx, a):
    cid = a.get("card") or ctx.extra.get("task_id")
    if cid:
        t = get(int(cid))
        return {"ok": True, "message": f"Card #{cid}", "card": {k: t[k] for k in ("id", "title", "body", "status", "assignee", "parents", "children", "result")},
                "comments": t["comments"][-10:]}
    cards = list_cards()
    return {"ok": True, "message": f"{len(cards)} cards", "cards": [{k: c[k] for k in ("id", "title", "status", "assignee")} for c in cards[:60]]}


@tool("kanban_complete", "Finish your current card. result: a short report of what you did and found.",
      {"result": {"type": "string"}}, ["result"], toolset="kanban")
def kanban_complete(ctx, a):
    tid = _mine(ctx)
    finish(tid, a.get("result") or "done", ctx.extra.get("profile") or "worker")
    return {"ok": True, "message": f"Card #{tid} is done"}


@tool("kanban_block", "Stop work on your current card because you need a person (a decision, access or information). Say exactly what you need.",
      {"reason": {"type": "string"}}, ["reason"], toolset="kanban")
def kanban_block(ctx, a):
    tid = _mine(ctx)
    block(tid, a.get("reason") or "needs help", ctx.extra.get("profile") or "worker")
    return {"ok": True, "message": f"Card #{tid} is blocked and waiting for a person"}


@tool("kanban_comment", "Add a comment to a card (your current card by default).",
      {"text": {"type": "string"}, "card": {"type": "integer"}}, ["text"], toolset="kanban")
def kanban_comment(ctx, a):
    cid = int(a.get("card") or _mine(ctx))
    comment(cid, ctx.extra.get("profile") or "agent", a.get("text", ""))
    return {"ok": True, "message": f"Commented on #{cid}"}


@tool("kanban_create", "Add a card to the board. Give assignee (a profile name) to have it worked on; leave it empty to park it for a person. "
      "depends_on lists card numbers that must be done first.",
      {"title": {"type": "string"}, "body": {"type": "string"}, "assignee": {"type": "string"},
       "depends_on": {"type": "array", "items": {"type": "integer"}}, "after_current": {"type": "boolean"}}, ["title"], toolset="kanban")
def kanban_create(ctx, a):
    deps = list(a.get("depends_on") or [])
    if a.get("after_current") and ctx.extra.get("task_id"):
        deps.append(int(ctx.extra["task_id"]))
    t = create(a.get("title", ""), a.get("body", ""), a.get("assignee", ""), deps, created_by=ctx.extra.get("profile") or "agent")
    return {"ok": True, "message": f"Created card #{t['id']} ({t['status']})", "id": t["id"]}
