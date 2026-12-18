"""Compact derived memory without changing source runs or verification records."""

import time

from .privacy import redact

TIERS = ("preferences", "episodic_runs", "entities_facts", "procedural_skills")


def remember(db, tier, key, body, source, confidence=1.0):
    if tier not in TIERS or not 0 <= confidence <= 1 or not source:
        raise ValueError("Invalid provenance")
    db.execute(
        """INSERT INTO memories VALUES(?,?,?,?,?,?)
        ON CONFLICT(tier,subject) DO UPDATE SET body=excluded.body,
        source=excluded.source,timestamp=excluded.timestamp,confidence=excluded.confidence""",
        (
            tier,
            redact(key),
            redact(body)[:2000],
            redact(source),
            time.time(),
            confidence,
        ),
    )
    db.execute(
        """DELETE FROM memories WHERE tier=? AND rowid IN
        (SELECT rowid FROM memories WHERE tier=? ORDER BY timestamp DESC,rowid DESC LIMIT -1 OFFSET 200)""",
        (tier, tier),
    )


def entries(db):
    return [
        dict(row)
        for row in db.execute("SELECT * FROM memories ORDER BY timestamp DESC")
    ]


def context(db):
    # Only explicit operator notes enter model context, never inferred facts or credentials.
    notes = db.execute(
        """SELECT subject,body FROM memories WHERE source='operator note'
        ORDER BY timestamp DESC LIMIT 8"""
    )
    return "\n".join(f"{key}: {value}" for key, value in notes)[:2000]
