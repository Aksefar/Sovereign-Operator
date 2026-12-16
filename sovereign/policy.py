"""Closed set of capabilities. Model and feed text never select tools."""

import time
from enum import StrEnum
from functools import wraps
from hashlib import sha256

from .store import write


class Tier(StrEnum):
    AUTO = "AUTOPILOT"
    BATCH = "BATCH_APPROVAL"
    SINGLE = "ONE_BY_ONE_APPROVAL"
    HUMAN = "HUMAN_ONLY"


POLICY = {
    "hunt": Tier.AUTO,
    "board_jobs": Tier.AUTO,
    "analyze": Tier.AUTO,
    "infer": Tier.AUTO,
    "assess_match": Tier.AUTO,
    "review_proof": Tier.AUTO,
    "directive": Tier.AUTO,
    "build": Tier.AUTO,
    "draft": Tier.AUTO,
    "brief": Tier.AUTO,
    "shortlist": Tier.BATCH,
    "stage": Tier.SINGLE,
    "message": Tier.HUMAN,
    "publish": Tier.HUMAN,
    "spend": Tier.HUMAN,
    "order": Tier.HUMAN,
    "production": Tier.HUMAN,
    "account": Tier.HUMAN,
}


def autopilot(func):
    @wraps(func)
    def checked(*args, **kwargs):
        if POLICY.get(func.__name__) != Tier.AUTO:
            raise PermissionError("Not an autopilot tool")
        return func(*args, **kwargs)

    return checked


def enqueue(db, key, lead, note, draft):
    title = lead["title"]
    manual = (
        ("publish", "Manually publish a reviewed case study")
        if lead["kind"] == "portfolio"
        else (
            "message",
            "Manually contact a verified recipient via a permitted channel",
        )
    )
    for tool, proposal in [
        ("shortlist", f"Add to private shortlist — {title}"),
        (
            "stage",
            f"Stage this draft in the private SQLite workspace — {title}\n{draft}",
        ),
        (manual[0], f"{manual[1]} — {title}\n{draft}"),
    ]:
        tier = POLICY[tool]
        human = tier == Tier.HUMAN
        action_id = sha256(f"{key}/{tool}".encode()).hexdigest()[:20]
        db.execute(
            """INSERT INTO actions(action_id, finding, tool, tier, proposed_action,
            rationale, source_evidence, risk_level, reversible, recommended_decision)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                action_id,
                key,
                tool,
                tier,
                proposal,
                note,
                lead["evidence"],
                "high" if human else "low",
                not human,
                "Hold until rights, accuracy, consent and local law are verified. Manual only."
                if human
                else "Approve only after reviewing the evidence and local scope.",
            ),
        )


def queue(db, all_states=False):
    sql = "SELECT * FROM actions WHERE (state!='pending' OR finding IN (SELECT key FROM eligible))"
    if not all_states:
        sql += " AND state='pending'"
    for row in db.execute(sql + " ORDER BY rowid"):
        yield dict(row, reversible=bool(row["reversible"]))


def decide(db, cfg, ids, approve):
    from .briefing import brief

    if not ids or len(ids) != len(set(ids)) or len(ids) > 100:
        raise ValueError("Choose 1-100 distinct action IDs")
    results = []
    with write(db):
        for aid in ids:
            row = db.execute(
                "SELECT * FROM actions WHERE action_id=? AND finding IN (SELECT key FROM eligible)",
                (aid,),
            ).fetchone()
            if not row or row["state"] != "pending":
                raise ValueError("Unknown, inactive or already decided action")
            tool, key = row["tool"], row["finding"]
            tier = POLICY.get(tool)
            if tier is None or tier == Tier.AUTO or tier != row["tier"]:
                raise PermissionError("Policy mismatch")
            if len(ids) > 1 and tier != Tier.BATCH:
                raise ValueError("Only BATCH_APPROVAL actions can be grouped")
            state, outcome = "rejected", "No action taken"
            if approve:
                state = "approved"
                if tier == Tier.HUMAN:
                    outcome = "Manual handoff only. Nothing sent or published."
                elif tool == "shortlist":
                    db.execute("INSERT INTO shortlist VALUES(?)", (key,))
                    outcome = "Added to private shortlist"
                elif tool == "stage":
                    db.execute(
                        "INSERT INTO staged SELECT key,draft FROM findings WHERE key=?",
                        (key,),
                    )
                    outcome = "Staged privately"
                else:
                    raise PermissionError("No approved handler")
            db.execute(
                "UPDATE actions SET state=?,decided=?,outcome=? WHERE action_id=?",
                (state, time.time(), outcome, aid),
            )
            db.execute(
                """UPDATE tasks SET state='completed',updated=? WHERE key=? AND state='awaiting_approval'
                AND NOT EXISTS(SELECT 1 FROM actions WHERE finding=? AND state='pending')""",
                (time.time(), key, key),
            )
            results.append(f"{aid} {state} — {outcome}")
        brief(db, cfg)
    return results
