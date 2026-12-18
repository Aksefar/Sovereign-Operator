"""One decision per immutable tool call. Codes expire and never enter the chat."""

import hashlib
import re
import secrets
import time
from contextlib import nullcontext

from .store import write

TTL = 600


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def request(db, message, risk):
    action_id = secrets.token_hex(10)
    code = secrets.token_hex(6).upper()
    db.execute(
        """INSERT INTO requests(action_id,message,risk,state,digest,expires)
        VALUES(?,?,?,'pending',?,?)""",
        (action_id, message, risk, digest(code), time.time() + TTL),
    )
    return action_id, code


def pending(db):
    return [
        dict(row)
        for row in db.execute(
            """
        SELECT action_id,conversation,tool,arguments,risk,expires FROM requests r
        JOIN messages m ON m.id=r.message WHERE state='pending' AND expires>?
        ORDER BY message""",
            (time.time(),),
        )
    ]


def decide(db, action_id, decision, via="local", code=None):
    if decision not in ("approve", "reject"):
        raise ValueError("Invalid decision")
    now = time.time()
    with nullcontext() if db.in_transaction else write(db):
        changed = db.execute(
            """UPDATE requests SET state=?,via=?,decided=?,digest=NULL
            WHERE state='pending' AND expires>? AND action_id=? AND (?='local' OR digest=?)""",
            (
                "approved" if decision == "approve" else "rejected",
                via,
                now,
                now,
                action_id,
                via,
                digest(code or ""),
            ),
        )
        return changed.rowcount == 1


def cancel(db, message=None):
    db.execute(
        """UPDATE requests SET state='cancelled',digest=NULL,decided=?
              WHERE state='pending' AND (? IS NULL OR message=?)""",
        (time.time(), message, message),
    )


def parse_reply(text):
    """Only accept an explicit first line, followed at most by quoted mail."""
    lines = text.strip().splitlines()
    if not lines:
        return None
    match = re.fullmatch(
        r"(APPROVE|REJECT)[ \t]+([0-9A-F]{12})", lines[0].strip(), re.I | re.ASCII
    )
    if not match or any(
        re.match(r"\s*(approve|reject|task|pause|resume|status)\b", line, re.I)
        for line in lines[1:]
    ):
        return None
    return match[1].lower(), match[2].upper()


def reply(db, action_id, channel, text):
    parsed = parse_reply(text)
    return bool(parsed and decide(db, action_id, parsed[0], channel, parsed[1]))


def alert(action_id, summary, risk, code):
    return (
        f"Sovereign Operator · action_id {action_id}\n"
        f"Action: {' '.join(summary.split())[:220]}\nRisk: {risk}\n"
        f"Reply within {TTL // 60} minutes with APPROVE {code} or REJECT {code}"
    )
