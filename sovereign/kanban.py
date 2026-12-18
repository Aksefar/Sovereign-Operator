"""Card ownership and transitions. Call worker hooks inside the worker transaction."""

import json
import time

from .memory import remember
from .privacy import redact
from .store import write
from .tools import ToolError

MANUAL = ("backlog", "queued", "in_progress", "blocked")
PRIORITIES = ("urgent", "high", "normal", "low")


def cards(db):
    return [
        dict(row, tags=json.loads(row["tags"]))
        for row in db.execute("""
        SELECT c.*, t.session, (t.id IS NOT NULL AND t.ended IS NULL) AS running
        FROM cards c LEFT JOIN turns t ON c.trace=t.id
        ORDER BY CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,
        updated DESC, c.id DESC""")
    ]


def metadata(title, priority, tags):
    title = redact(" ".join(title.split()))
    tags = list(dict.fromkeys(redact(t.strip()) for t in tags.split(",") if t.strip()))
    if (
        not title
        or len(title) > 12000
        or priority not in PRIORITIES
        or len(tags) > 10
        or any(len(t) > 32 for t in tags)
    ):
        raise ToolError("Enter a title and up to ten tags of 32 characters each.")
    return title, priority, json.dumps(tags)


def create(
    db,
    title,
    priority="normal",
    tags="",
    state="backlog",
    *,
    source=None,
    trace=None,
    receipt=None,
    run=None,
):
    if state not in MANUAL and trace is None:
        raise ToolError("Only verified work and live requests can enter that column.")
    return db.execute(
        """INSERT INTO cards(title,priority,tags,state,updated,source,trace,receipt,run_id)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            *metadata(title, priority, tags),
            state,
            time.time(),
            source,
            trace,
            receipt,
            run,
        ),
    ).lastrowid


def get_card(db, cid):
    row = db.execute(
        """SELECT c.*,t.session,t.ended FROM cards c LEFT JOIN turns t ON c.trace=t.id WHERE c.id=?""",
        (cid,),
    ).fetchone()
    if not row:
        raise ToolError("Card no longer exists.")
    return row


def managed(row):
    return (row["source"] or "").startswith("job:") or (
        row["trace"] and not row["ended"]
    )


def change(db, data):
    with write(db):
        action = data["action"]
        if action == "create":
            return create(
                db,
                data["title"],
                data.get("priority", "normal"),
                data.get("tags", ""),
                data.get("state", "backlog"),
            )
        if action == "goal":
            mid = int(data["message"])
            row = db.execute(
                """SELECT m.body,t.id,t.state,t.receipt FROM messages m
                LEFT JOIN turns t ON t.id=m.id WHERE m.id=? AND role='user'""",
                (mid,),
            ).fetchone()
            if not row:
                raise ToolError("Select a chat goal.")
            source = f"goal:{mid}"
            known = db.execute(
                "SELECT id FROM cards WHERE source=? OR trace=?", (source, mid)
            ).fetchone()
            if known:
                return known[0]
            return create(
                db,
                row["body"],
                state=row["state"] or "backlog",
                source=source,
                trace=row["id"],
                receipt=row["receipt"],
            )
        if action == "brief":
            row = db.execute(
                """SELECT proposed_action,run_id,action_id FROM actions JOIN findings ON finding=key
                WHERE action_id=? AND state='approved'""",
                (data["id"],),
            ).fetchone()
            if not row:
                raise ToolError("Approve this item first.")
            source = "brief:" + row["action_id"]
            known = db.execute(
                "SELECT id FROM cards WHERE source=?", (source,)
            ).fetchone()
            return (
                known[0]
                if known
                else create(
                    db, row["proposed_action"], source=source, run=row["run_id"]
                )
            )
        row = get_card(db, int(data["id"]))
        if "updated" in data and row["updated"] != float(data["updated"]):
            raise ToolError("Card changed. Reopen it to see the latest state.")
        if action == "delete":
            if managed(row):
                raise ToolError("This card is managed by the worker.")
            db.execute("DELETE FROM cards WHERE id=?", (row["id"],))
            return row["id"]
        if action != "edit":
            raise ToolError("Unknown board action.")
        title, priority, tags = metadata(
            data.get("title", row["title"]),
            data.get("priority", row["priority"]),
            data.get("tags", ",".join(json.loads(row["tags"]))),
        )
        state = data.get("state", row["state"])
        if state != row["state"] and (managed(row) or state not in MANUAL):
            raise ToolError(
                "That transition requires the worker, approval gate or a verified result."
            )
        if title != row["title"] and (managed(row) or row["trace"]):
            raise ToolError("A linked goal cannot be renamed.")
        db.execute(
            """UPDATE cards SET title=?,priority=?,tags=?,state=?,updated=?,
            receipt=CASE WHEN state=? THEN receipt END WHERE id=?""",
            (title, priority, tags, state, time.time(), state, row["id"]),
        )
        return row["id"]


def start(db, mid, session, skill, card):
    db.execute(
        "INSERT INTO turns(id,session,state,skill) VALUES(?,?,'in_progress',?)",
        (mid, session, skill),
    )
    if card:
        row = get_card(db, card["id"])
        if managed(row) or row["updated"] != card["updated"] or row["state"] == "done":
            raise ToolError("Card is locked or changed.")
        db.execute(
            "UPDATE cards SET trace=?,state='in_progress',updated=?,receipt=NULL WHERE id=?",
            (mid, time.time(), card["id"]),
        )


def transition(db, trace, state, receipt=None, *, finish=False):
    now = time.time()
    if not db.execute(
        "UPDATE turns SET state=?,receipt=?,ended=? WHERE id=? AND ended IS NULL",
        (state, receipt, now if finish else None, trace),
    ).rowcount:
        return
    db.execute(
        "UPDATE cards SET state=?,receipt=?,updated=? WHERE trace=?",
        (state, receipt, now, trace),
    )
    if finish:
        remember(
            db, "episodic_runs", f"Turn {trace}", receipt or state, f"trace:{trace}"
        )


def finish_turn(db, trace, success):
    with write(db):
        rows = list(
            db.execute(
                "SELECT kind,digest FROM checks WHERE trace=? ORDER BY message",
                (trace,),
            )
        )
        if success and rows:
            kind, digest = rows[-1]
            transition(
                db,
                trace,
                "done",
                f"{len(rows)} checked · {kind} · SHA-256 {digest}",
                finish=True,
            )
        elif success:
            transition(db, trace, "backlog", finish=True)
        else:
            transition(db, trace, "blocked", finish=True)


def schedule(db, key, title, state, run=None, receipt=None):
    db.execute(
        """INSERT INTO cards(title,state,priority,tags,updated,source,run_id,receipt)
        VALUES(?,?,'normal','[]',?,?,?,?) ON CONFLICT(source) DO UPDATE SET
        state=excluded.state,updated=excluded.updated,run_id=excluded.run_id,receipt=excluded.receipt""",
        (redact(title), state, time.time(), "job:" + key, run, receipt),
    )


def failed_jobs(db):
    db.execute(
        """UPDATE cards SET state='blocked',updated=? WHERE EXISTS(
        SELECT 1 FROM tasks t WHERE cards.source='job:'||t.key AND cards.run_id=t.run_id AND t.state='failed')
        AND state IN ('queued','in_progress')""",
        (time.time(),),
    )


def decided(db, key):
    actions = list(
        db.execute(
            """SELECT state,tier,outcome, CASE tool
             WHEN 'shortlist' THEN EXISTS (SELECT 1 FROM shortlist WHERE finding=a.finding)
             WHEN 'stage' THEN EXISTS (SELECT 1 FROM staged s JOIN findings f ON s.finding=f.key
                WHERE s.finding=a.finding AND s.body=f.draft) ELSE 0 END AS checked
             FROM actions a WHERE finding=?""",
            (key,),
        )
    )
    if any(a["state"] == "pending" for a in actions):
        return
    verified = bool(actions) and all(
        a["state"] == "approved" and a["tier"] != "HUMAN_ONLY" and a["checked"]
        for a in actions
    )
    receipt = (
        " · ".join(a["outcome"] for a in actions if a["outcome"])
        or "No recorded receipt"
    )
    db.execute(
        "UPDATE cards SET state=?,receipt=?,updated=? WHERE source=?",
        ("done" if verified else "blocked", receipt, time.time(), "job:" + key),
    )
    remember(db, "episodic_runs", key, receipt, "finding:" + key)


def sync_eligibility(db):
    """Inactive sources must not leave the board waiting for an unavailable action."""
    db.execute(
        """UPDATE cards SET
        state=CASE WHEN substr(source,5) IN (SELECT key FROM eligible)
            THEN 'awaiting_approval' ELSE 'blocked' END, updated=?
        WHERE source LIKE 'job:%' AND EXISTS (
            SELECT 1 FROM actions WHERE finding=substr(cards.source,5) AND state='pending')
            AND (state='awaiting_approval') != (substr(source,5) IN (SELECT key FROM eligible))""",
        (time.time(),),
    )


def backfill(db):
    """Upgrade pre-board workspaces once. Never infer historical chat success."""
    with write(db):
        if db.execute("PRAGMA user_version").fetchone()[0]:
            return
        db.execute("""INSERT OR IGNORE INTO turns(id,session,state,ended)
            SELECT id,conversation,'backlog',created FROM messages WHERE role='user'""")
        for row in db.execute("SELECT key,lead FROM inputs"):
            schedule(db, row["key"], json.loads(row["lead"])["title"], "queued")
        for row in db.execute("SELECT * FROM tasks ORDER BY run_id"):
            state = {
                "running": "in_progress",
                "failed": "blocked",
                "queued": "queued",
            }.get(row["state"], "blocked")
            schedule(db, row["key"], row["title"], state, row["run_id"])
        for row in db.execute("SELECT key,lead,run_id FROM findings"):
            key = row["key"]
            schedule(
                db,
                key,
                json.loads(row["lead"])["title"],
                "awaiting_approval",
                row["run_id"],
            )
            decided(db, key)
        sync_eligibility(db)
        db.execute("PRAGMA user_version=1")
