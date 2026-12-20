"""Token usage log (SQLite). Powers the Analytics page."""
import sqlite3
import time
from contextlib import closing

from .. import config

SCHEMA = """CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, session_id TEXT, connection TEXT, model TEXT,
  prompt INTEGER, completion INTEGER, ms INTEGER, ok INTEGER, error TEXT, estimated INTEGER);
CREATE INDEX IF NOT EXISTS usage_ts ON usage(ts);"""


def _con():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "analytics.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if "uid" not in [r[1] for r in con.execute("PRAGMA table_info(usage)")]:   # older databases get the new column
        con.execute("ALTER TABLE usage ADD COLUMN uid TEXT")
        con.execute("CREATE INDEX IF NOT EXISTS usage_uid ON usage(uid, ts)")
        con.commit()
    return con


def record(session_id, connection, model, prompt, completion, ms, ok=True, error="", estimated=False, uid=None):
    try:
        with closing(_con()) as con:
            con.execute("INSERT INTO usage(ts,session_id,connection,model,prompt,completion,ms,ok,error,estimated,uid) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (time.time(), session_id or "", connection, model, prompt or 0, completion or 0, ms,
                         1 if ok else 0, (error or "")[:300], 1 if estimated else 0, uid or ""))
            con.commit()
    except sqlite3.Error:
        pass  # analytics must never break a chat


def summary(days=7):
    since = time.time() - days * 86400
    with closing(_con()) as con:
        tot = con.execute("SELECT COUNT(*) n, COALESCE(SUM(prompt),0) p, COALESCE(SUM(completion),0) c, "
                          "COALESCE(SUM(ok=0),0) bad, COALESCE(AVG(ms),0) ms FROM usage WHERE ts>=?", (since,)).fetchone()
        per_day = con.execute("SELECT date(ts,'unixepoch') d, COUNT(*) n, SUM(prompt) p, SUM(completion) c FROM usage "
                              "WHERE ts>=? GROUP BY d ORDER BY d", (since,)).fetchall()
        per_model = con.execute("SELECT model, COUNT(*) n, SUM(prompt) p, SUM(completion) c, SUM(ok=0) bad FROM usage "
                                "WHERE ts>=? GROUP BY model ORDER BY n DESC", (since,)).fetchall()
        recent_err = con.execute("SELECT ts, model, error FROM usage WHERE ok=0 AND ts>=? ORDER BY id DESC LIMIT 8",
                                 (since,)).fetchall()
    return {"days": days,
            "totals": {"requests": tot["n"], "prompt_tokens": tot["p"], "completion_tokens": tot["c"],
                       "failed": tot["bad"], "avg_ms": int(tot["ms"])},
            "per_day": [dict(r) for r in per_day], "per_model": [dict(r) for r in per_model],
            "recent_errors": [dict(r) for r in recent_err]}
