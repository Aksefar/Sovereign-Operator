"""One connection per worker or HTTP request. Keep write transactions short."""

import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS preferences(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversations(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY, conversation INTEGER NOT NULL REFERENCES conversations,
 created REAL NOT NULL, role TEXT NOT NULL, body TEXT NOT NULL,
 model TEXT, tool TEXT, arguments TEXT, image BLOB, active INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS thread ON messages(conversation,id);
CREATE TABLE IF NOT EXISTS requests(
 action_id TEXT PRIMARY KEY, message INTEGER UNIQUE REFERENCES messages,
 risk TEXT NOT NULL, state TEXT NOT NULL, digest TEXT UNIQUE, expires REAL NOT NULL,
 decided REAL, via TEXT
);
CREATE TABLE IF NOT EXISTS scheduler(
 id INTEGER PRIMARY KEY CHECK(id=1), next_run REAL DEFAULT 0, failures INTEGER DEFAULT 0,
 heartbeat REAL, daemon_seen REAL, daemon_state TEXT DEFAULT 'unknown'
);
INSERT OR IGNORE INTO scheduler(id) VALUES(1);
CREATE TABLE IF NOT EXISTS runs(
 id INTEGER PRIMARY KEY, started REAL, ended REAL, status TEXT, detail TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_worker ON runs(status) WHERE status='running';
CREATE TABLE IF NOT EXISTS usage(
 day TEXT PRIMARY KEY, cycles INTEGER DEFAULT 0, calls INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, budget_debit INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS inputs(
 key TEXT PRIMARY KEY,goal TEXT NOT NULL,lead TEXT NOT NULL,created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS models(
 id TEXT PRIMARY KEY, source TEXT NOT NULL, spec TEXT NOT NULL, enabled INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS model_limits(
 id TEXT PRIMARY KEY REFERENCES models ON DELETE CASCADE,
 daily_token_limit INTEGER NOT NULL, rpm_limit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS model_health(
 id TEXT PRIMARY KEY, cooldown_until REAL DEFAULT 0, last_error TEXT, failures INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS routes(
 id INTEGER PRIMARY KEY, created REAL NOT NULL, day TEXT NOT NULL, run_id INTEGER REFERENCES runs,
 task_type TEXT NOT NULL, complexity TEXT NOT NULL, chosen_model TEXT, reason TEXT NOT NULL,
 fallback_chain_used TEXT NOT NULL, outcome TEXT NOT NULL, prompt_tokens INTEGER,
 completion_tokens INTEGER, tokens_used INTEGER GENERATED ALWAYS AS (prompt_tokens+completion_tokens), budget_debit INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS daily_routes ON routes(day,chosen_model);
CREATE INDEX IF NOT EXISTS minute_routes ON routes(chosen_model,created);
CREATE TABLE IF NOT EXISTS goals(name TEXT PRIMARY KEY, spec TEXT, active INTEGER);
CREATE TABLE IF NOT EXISTS eligible(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS findings(
 key TEXT PRIMARY KEY, run_id INTEGER REFERENCES runs, goal TEXT REFERENCES goals,
 lead TEXT, note TEXT, draft TEXT, proof TEXT, created REAL
);
CREATE TABLE IF NOT EXISTS tasks(
 run_id INTEGER REFERENCES runs, key TEXT, title TEXT NOT NULL, state TEXT NOT NULL,
 updated REAL NOT NULL, PRIMARY KEY(run_id,key)
);
CREATE INDEX IF NOT EXISTS trace_run ON routes(run_id,id);
CREATE INDEX IF NOT EXISTS finding_run ON findings(run_id);
CREATE TABLE IF NOT EXISTS actions(
 action_id TEXT PRIMARY KEY, finding TEXT REFERENCES findings, tool TEXT, tier TEXT,
 proposed_action TEXT, rationale TEXT, source_evidence TEXT, risk_level TEXT,
 reversible INTEGER, recommended_decision TEXT, state TEXT DEFAULT 'pending',
 decided REAL, outcome TEXT, UNIQUE(finding, tool)
);
CREATE TABLE IF NOT EXISTS shortlist(finding TEXT PRIMARY KEY REFERENCES findings);
CREATE TABLE IF NOT EXISTS staged(finding TEXT PRIMARY KEY REFERENCES findings, body TEXT);
CREATE TABLE IF NOT EXISTS memories(
 tier TEXT, subject TEXT, body TEXT NOT NULL, source TEXT NOT NULL, timestamp REAL,
 confidence REAL CHECK(confidence BETWEEN 0 AND 1), PRIMARY KEY(tier,subject)
);
CREATE TABLE IF NOT EXISTS skills(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE, version INTEGER NOT NULL,
 parent INTEGER REFERENCES skills, session INTEGER REFERENCES conversations,
 manifest TEXT NOT NULL, created REAL NOT NULL, UNIQUE(name,version)
);
CREATE TABLE IF NOT EXISTS mcp_servers(name TEXT PRIMARY KEY, url TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS turns(
 id INTEGER PRIMARY KEY REFERENCES messages, session INTEGER REFERENCES conversations,
 state TEXT NOT NULL, ended REAL, receipt TEXT, skill INTEGER REFERENCES skills
);
CREATE TABLE IF NOT EXISTS checks(
 message INTEGER PRIMARY KEY REFERENCES messages, trace INTEGER NOT NULL REFERENCES turns,
 kind TEXT NOT NULL, digest TEXT NOT NULL, checked REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS checks_trace ON checks(trace);
CREATE TABLE IF NOT EXISTS cards(
 id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, state TEXT NOT NULL,
 priority TEXT NOT NULL, tags TEXT NOT NULL, updated REAL NOT NULL, trace INTEGER UNIQUE REFERENCES turns,
 source TEXT UNIQUE, run_id INTEGER REFERENCES runs, receipt TEXT,
 CHECK(state IN ('backlog','queued','in_progress','awaiting_approval','done','blocked')),
 CHECK(state!='done' OR length(coalesce(receipt,''))>0)
);
CREATE TABLE IF NOT EXISTS deliveries(
 channel TEXT, identity TEXT, received REAL NOT NULL, PRIMARY KEY(channel,identity)
);
CREATE TABLE IF NOT EXISTS brief(id INTEGER PRIMARY KEY CHECK(id=1), created REAL, body TEXT);
"""


def connect(cfg, initialize=True):
    cfg.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(
        cfg.home / "sovereign.sqlite3", timeout=10, isolation_level=None
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    if initialize:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            from .kanban import backfill

            backfill(db)
    return db


@contextmanager
def write(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def day(now):
    return datetime.fromtimestamp(now, timezone.utc).date().isoformat()


def usage(db, now):
    row = db.execute("SELECT * FROM usage WHERE day=?", (day(now),)).fetchone()
    return (
        dict(row)
        if row
        else dict(day=day(now), cycles=0, calls=0, tokens=0, budget_debit=0)
    )


def status(db):
    result = dict(db.execute("SELECT * FROM scheduler").fetchone())
    result["paused"] = bool(
        db.execute(
            """SELECT 1 FROM preferences WHERE name='paused' AND value='true'"""
        ).fetchone()
    )
    result["usage"] = usage(db, time.time())
    result["pending"] = db.execute(
        "SELECT COUNT(*) FROM actions JOIN eligible ON finding=key WHERE state='pending'"
    ).fetchone()[0]
    result["pending"] += db.execute(
        "SELECT count(*) FROM requests WHERE state='pending' AND expires>?",
        (time.time(),),
    ).fetchone()[0]
    result["recent"] = [
        dict(r) for r in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 5")
    ]
    result["active_goals"] = [
        r[0] for r in db.execute("SELECT name FROM goals WHERE active")
    ]
    return result


def sync_sources(db, cfg, eligible):
    """Replace the reviewable set only after reading every configured source."""
    db.execute("UPDATE goals SET active=0")
    db.executemany(
        """INSERT INTO goals VALUES(?,?,1)
        ON CONFLICT(name) DO UPDATE SET spec=excluded.spec, active=1""",
        [(g["name"], json.dumps(g)) for g in cfg.goals],
    )
    db.execute(
        """INSERT OR IGNORE INTO goals SELECT DISTINCT goal,'{}',1 FROM inputs"""
    )
    db.execute("UPDATE goals SET active=1 WHERE name IN (SELECT goal FROM inputs)")
    db.execute("DELETE FROM eligible")
    db.executemany("INSERT INTO eligible VALUES(?)", ((key,) for key in eligible))
