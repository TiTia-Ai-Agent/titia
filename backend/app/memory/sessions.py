"""Conversation history in SQLite (WAL mode) with an FTS5 full-text index."""
import json
import re
import sqlite3
import time
import uuid
from contextlib import closing

from .. import config
from . import files

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, title TEXT, platform TEXT, system_prompt TEXT,
  turns INTEGER DEFAULT 0, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT,
  content TEXT, meta TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS session_meta(session_id TEXT, key TEXT, value TEXT, PRIMARY KEY(session_id, key));
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS msg_ai AFTER INSERT ON messages WHEN new.role IN ('user','assistant') BEGIN
  INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS msg_ad AFTER DELETE ON messages WHEN old.role IN ('user','assistant') BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
"""

_ready = set()


def forget(uid):
    """Call after a user's folder is moved or removed, so the next use sets the database up again."""
    _ready.discard(str(config.DATA_DIR / "users" / uid))


def _connect(uid):
    d = files.user_dir(uid)
    con = sqlite3.connect(d / "sessions.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    if str(d) not in _ready:
        con.executescript(SCHEMA)
        cols = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
        for col, typ in (("summary", "TEXT"), ("summary_upto", "INTEGER DEFAULT 0"), ("parent_id", "TEXT")):
            if col not in cols:
                con.execute(f"ALTER TABLE sessions ADD COLUMN {col} {typ}")
        con.commit()
        _ready.add(str(d))
    return con


def _run(uid, sql, args=(), one=False, write=False):
    with closing(_connect(uid)) as con:
        cur = con.execute(sql, args)
        if write:
            con.commit()
            return cur.lastrowid
        rows = cur.fetchall()
        return (rows[0] if rows else None) if one else rows


def create(uid, platform, system_prompt, title="New chat"):
    sid = uuid.uuid4().hex[:12]
    now = time.time()
    _run(uid, "INSERT INTO sessions(id,title,platform,system_prompt,turns,created,updated) VALUES(?,?,?,?,0,?,?)",
         (sid, title, platform, system_prompt, now, now), write=True)
    return sid


def get(uid, sid):
    row = _run(uid, "SELECT * FROM sessions WHERE id=?", (sid,), one=True)
    return dict(row) if row else None


def list_sessions(uid, limit=100, exclude=None):
    """Newest first. exclude="batch" leaves out the chats a batch run made, so 200 prompts do not bury real chats."""
    rows = _run(uid, "SELECT id,title,platform,turns,updated FROM sessions WHERE platform != ? ORDER BY updated DESC LIMIT ?",
                (exclude or "", limit))
    return [dict(r) for r in rows]


def delete(uid, sid):
    _run(uid, "DELETE FROM session_meta WHERE session_id=?", (sid,), write=True)
    _run(uid, "DELETE FROM messages WHERE session_id=?", (sid,), write=True)
    _run(uid, "DELETE FROM sessions WHERE id=?", (sid,), write=True)


def add_message(uid, sid, role, content, meta=None):
    _run(uid, "INSERT INTO messages(session_id,role,content,meta,ts) VALUES(?,?,?,?,?)",
         (sid, role, content or "", json.dumps(meta) if meta else None, time.time()), write=True)
    if role == "user":
        title = re.sub(r"\s+", " ", content).strip()[:48] or "New chat"
        _run(uid, "UPDATE sessions SET title=CASE WHEN title='New chat' THEN ? ELSE title END, updated=? WHERE id=?",
             (title, time.time(), sid), write=True)
    else:
        _run(uid, "UPDATE sessions SET updated=? WHERE id=?", (time.time(), sid), write=True)


def bump_turn(uid, sid):
    _run(uid, "UPDATE sessions SET turns=turns+1 WHERE id=?", (sid,), write=True)
    return _run(uid, "SELECT turns FROM sessions WHERE id=?", (sid,), one=True)["turns"]


def _neutral(rows):
    out = []
    for r in rows:
        meta = json.loads(r["meta"]) if r["meta"] else {}
        m = {"role": r["role"], "content": r["content"]}
        if r["role"] == "assistant" and meta.get("tool_calls"):
            m["tool_calls"] = meta["tool_calls"]
        if r["role"] == "tool":
            m["tool_call_id"] = meta.get("tool_call_id")
            m["name"] = meta.get("name")
        out.append(m)
    return out


def rows_after_summary(uid, sid):
    sess = get(uid, sid) or {}
    return _run(uid, "SELECT id,role,content,meta FROM messages WHERE session_id=? AND id>? ORDER BY id",
                (sid, sess.get("summary_upto") or 0))


def neutral_messages(uid, sid, limit=80):
    """History in the provider-neutral format used by the agent loop.
    If the chat was compressed, the summary stands in for everything before summary_upto."""
    sess = get(uid, sid) or {}
    rows = list(rows_after_summary(uid, sid))[-limit:]
    while rows and rows[0]["role"] != "user":  # never start with an orphan tool result
        rows.pop(0)
    out = _neutral(rows)
    if sess.get("summary"):
        out = [{"role": "user", "content": "[Summary of our earlier conversation, written by you]\n" + sess["summary"]},
               {"role": "assistant", "content": "Understood. I will continue from that summary."}] + out
    return out


def set_summary(uid, sid, summary, upto_id):
    _run(uid, "UPDATE sessions SET summary=?, summary_upto=? WHERE id=?", (summary, upto_id, sid), write=True)


def rename(uid, sid, title):
    _run(uid, "UPDATE sessions SET title=? WHERE id=?", (title.strip()[:80] or "Chat", sid), write=True)


def fork(uid, sid):
    """Copy a conversation into a new session so the person can try another direction."""
    src = get(uid, sid)
    if not src:
        raise ValueError("unknown session")
    nid = create(uid, src["platform"], src["system_prompt"], title=("Fork: " + src["title"])[:60])
    for r in _run(uid, "SELECT role,content,meta,ts FROM messages WHERE session_id=? ORDER BY id", (sid,)):
        _run(uid, "INSERT INTO messages(session_id,role,content,meta,ts) VALUES(?,?,?,?,?)",
             (nid, r["role"], r["content"], r["meta"], r["ts"]), write=True)
    _run(uid, "UPDATE sessions SET parent_id=? WHERE id=?", (sid, nid), write=True)  # full history copied, no summary
    return nid


def ui_messages(uid, sid):
    """What the apps show: user and assistant text, plus a small chip per tool call."""
    rows = _run(uid, "SELECT role,content,meta FROM messages WHERE session_id=? ORDER BY id", (sid,))
    out = []
    for r in rows:
        meta = json.loads(r["meta"]) if r["meta"] else {}
        if r["role"] == "tool":
            try:
                msg = json.loads(r["content"]).get("message") or "done"
            except Exception:
                msg = "done"
            out.append({"role": "tool", "name": meta.get("name"), "content": msg})
        elif r["content"].strip():
            row = {"role": r["role"], "content": r["content"]}
            if meta.get("goal"):
                row["goal"] = True
            out.append(row)
    return out


def search(uid, query, limit=5, exclude=None):
    words = re.findall(r"\w+", query or "", re.UNICODE)[:8]
    if not words:
        return []
    fts = " OR ".join(f'"{w}"' for w in words)
    sql = (
        "SELECT m.session_id, m.role, s.title, m.ts, snippet(messages_fts, 0, '**', '**', '...', 14) AS snip "
        "FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
        "JOIN sessions s ON s.id = m.session_id "
        "WHERE messages_fts MATCH ? AND (? IS NULL OR m.session_id != ?) ORDER BY rank LIMIT ?"
    )
    rows = _run(uid, sql, (fts, exclude, exclude, limit))
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- per-session settings (goal, personality, ...)
def meta_get(uid, sid, key, default=None):
    row = _run(uid, "SELECT value FROM session_meta WHERE session_id=? AND key=?", (sid, key), one=True)
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except ValueError:
        return default


def meta_set(uid, sid, key, value):
    if value is None:
        _run(uid, "DELETE FROM session_meta WHERE session_id=? AND key=?", (sid, key), write=True)
    else:
        _run(uid, "INSERT OR REPLACE INTO session_meta(session_id,key,value) VALUES(?,?,?)",
             (sid, key, json.dumps(value, ensure_ascii=False)), write=True)


def pop_last_exchange(uid, sid):
    """Remove the last user message and everything after it (the answer, tool calls). Returns that user text,
    or None if there is no user message. Used by /undo and /retry."""
    row = _run(uid, "SELECT id, content FROM messages WHERE session_id=? AND role='user' ORDER BY id DESC LIMIT 1",
               (sid,), one=True)
    if not row:
        return None
    _run(uid, "DELETE FROM messages WHERE session_id=? AND id>=?", (sid, row["id"]), write=True)
    sess = get(uid, sid) or {}
    if (sess.get("summary_upto") or 0) >= row["id"]:  # the summary covered messages that are gone now
        set_summary(uid, sid, None, 0)
    _run(uid, "UPDATE sessions SET turns=MAX(turns-1,0), updated=? WHERE id=?", (time.time(), sid), write=True)
    return row["content"]


def export_jsonl(uid, since=0, limit=500):
    """One JSON object per conversation (system prompt, messages, tool calls) for training or backup."""
    out = []
    for s in _run(uid, "SELECT id,title,platform,system_prompt,created FROM sessions WHERE created>=? ORDER BY created LIMIT ?",
                  (since, limit)):
        msgs = [{"from": "system", "value": s["system_prompt"]}]
        for r in _run(uid, "SELECT role,content,meta FROM messages WHERE session_id=? ORDER BY id", (s["id"],)):
            meta = json.loads(r["meta"]) if r["meta"] else {}
            m = {"from": {"user": "human", "assistant": "gpt", "tool": "tool"}.get(r["role"], r["role"]), "value": r["content"]}
            if meta.get("tool_calls"):
                m["tool_calls"] = meta["tool_calls"]
            if r["role"] == "tool":
                m["name"] = meta.get("name")
            msgs.append(m)
        out.append({"id": s["id"], "title": s["title"], "platform": s["platform"], "conversations": msgs})
    return out
