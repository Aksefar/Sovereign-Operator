"""User-owned work requests, with no default content or inferred permissions."""

import json
import time
from hashlib import sha256

from .kanban import schedule
from .policy import POLICY, Tier
from .privacy import redact
from .store import write

ACTIONS = tuple(k for k, tier in POLICY.items() if tier != Tier.AUTO)
ESTIMATES = {
    "payoff": (0, 1000000),
    "chance": (0, 1),
    "minutes": (1, 100000),
    "points": (0, 5),
}


def clean(text, limit):
    if not isinstance(text, str) or not text.strip() or len(text) > limit:
        raise ValueError(f"Expected nonempty text up to {limit} characters")
    result = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    if not result:
        raise ValueError("Text contains no printable content")
    return redact(result)


def validate(lead):
    for k, n in [("title", 240), ("evidence", 1200), ("step", 500)]:
        lead[k] = clean(lead[k], n)
    if lead["kind"] not in ("income", "portfolio") or lead["project"] not in (
        "text",
        "csv",
    ):
        raise ValueError("Unknown opportunity kind or project")
    actions = lead.get("actions")
    if (
        not isinstance(actions, list)
        or not actions
        or any(a not in ACTIONS for a in actions)
        or len(actions) != len(set(actions))
    ):
        raise ValueError("Specify distinct actions for review")
    for k, (lo, hi) in ESTIMATES.items():
        if k in lead and (type(lead[k]) not in (int, float) or not lo <= lead[k] <= hi):
            raise ValueError(f"Invalid {k}")
    if ("chance" in lead) != ("payoff" in lead):
        raise ValueError("Include both payoff and probability or leave both empty")
    return lead


def identity(goal, lead):
    return sha256(json.dumps([goal, lead], sort_keys=True).encode()).hexdigest()[:24]


def submit(db, *, goal, title, evidence, step, kind, action, **estimates):
    goal = clean(goal, 240)
    if estimates.keys() - ESTIMATES.keys():
        raise ValueError("Unexpected task fields")
    lead = validate(
        dict(
            title=title,
            kind=kind,
            evidence=evidence,
            step=step,
            actions=[action],
            project="text",
            **{k: float(v) for k, v in estimates.items() if v is not None},
        )
    )
    key = identity(goal, lead)
    with write(db):
        added = db.execute(
            "INSERT OR IGNORE INTO inputs VALUES(?,?,?,?)",
            (key, goal, json.dumps(lead), time.time()),
        )
        if added.rowcount:
            schedule(db, key, lead["title"], "queued")
    return key


def has_sources(db, cfg):
    # File sources need polling. Direct submissions only need a run until processed.
    return bool(
        cfg.goals
        or db.execute(
            "SELECT 1 FROM inputs WHERE key NOT IN (SELECT key FROM findings) LIMIT 1"
        ).fetchone()
        or db.execute(
            "SELECT 1 FROM eligible WHERE key NOT IN (SELECT key FROM inputs) LIMIT 1"
        ).fetchone()
        or db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone()
    )
