"""Read models for the cockpit and validated operator settings."""

import json
import os
import time
from dataclasses import replace

from .briefing import brief, priorities
from .builder import FILES
from .config import LIMITS, effective, env_path, validate_limits
from .inputs import has_sources
from .policy import queue
from .registry import sync
from .router import events, roster
from .store import status, write

AGENTS = {
    "classification": "Lead Hunter",
    "research": "Research Analyst",
    "coding": "Portfolio Builder",
    "drafting": "Outreach Drafter",
    "reasoning": "Brief Synthesizer",
}


def activity(db, run=None):
    """Merge persisted run, agent and decision timestamps into one ordered feed."""
    log = []

    def record(at, session, agent, message, level="info", model=None, **details):
        log.append(
            dict(
                at=at,
                run=session,
                agent=agent,
                message=message,
                severity=level,
                model=model,
                **details,
            )
        )

    def rows(query, field, order):
        if run is None:
            return db.execute(query + " ORDER BY " + order + " DESC LIMIT 100")
        return db.execute(query + " WHERE " + field + "=?", (run,))

    for r in rows("SELECT * FROM runs", "id", "id"):
        record(r["started"], r["id"], "Supervisor", "Discovery cycle started")
        if r["ended"]:
            ok = r["status"] == "ok"
            detail = r["detail"] or "Worker stopped before reporting"
            record(
                r["ended"],
                r["id"],
                "Supervisor",
                ("Cycle complete · " + detail)
                if ok
                else "Cycle " + r["status"] + " · " + detail,
                "success" if ok else "error",
            )
    for r in rows("SELECT * FROM routes", "run_id", "id"):
        agent = AGENTS[r["task_type"]]
        message = f"{r['task_type'].capitalize()} response received"
        chain = json.loads(r["fallback_chain_used"])
        level = "info"
        if r["outcome"] == "reserved":
            message = "Waiting for model response"
        elif r["outcome"] in ("failed", "interrupted"):
            level = "error"
            message = r["reason"]
        elif r["outcome"] == "skipped":
            message = "Inference skipped · " + r["reason"]
            level = "warning" if chain else "info"
        elif chain:
            level = "warning"
            message = "Fallback · " + message
        record(
            r["created"],
            r["run_id"],
            agent,
            message,
            level,
            r["chosen_model"],
            reason=r["reason"],
            chain=chain,
            tokens=r["tokens_used"],
            outcome=r["outcome"],
            debit=r["budget_debit"],
        )
    for r in rows("SELECT created,run_id,lead FROM findings", "run_id", "created"):
        record(
            r["created"],
            r["run_id"],
            "Approval Gate",
            "Review requested · " + json.loads(r["lead"])["title"],
            "warning",
        )
    for r in rows(
        """SELECT decided,run_id,tool,state FROM actions a
        JOIN findings f ON f.key=a.finding AND a.decided IS NOT NULL""",
        "run_id",
        "decided",
    ):
        record(
            r["decided"],
            r["run_id"],
            "Operator",
            f"{r['tool'].capitalize()} {r['state']}",
            "success" if r["state"] == "approved" else "info",
        )
    log.sort(key=lambda item: item["at"], reverse=True)
    return log[:100] if run is None else log


def board(db):
    # Include findings from databases that predate the task table.
    return [
        dict(row)
        for row in db.execute("""
        SELECT NULL AS run_id,key,json_extract(lead,'$.title') AS title,'queued' AS state,created AS updated FROM inputs
        WHERE NOT EXISTS(SELECT 1 FROM tasks t WHERE t.key=inputs.key)
        UNION ALL
        SELECT run_id,key,title,state,updated FROM tasks
        WHERE state!='awaiting_approval' OR key IN (SELECT key FROM eligible)
        UNION ALL
        SELECT f.run_id,f.key,json_extract(f.lead,'$.title'),
            CASE WHEN EXISTS(SELECT 1 FROM actions WHERE finding=f.key AND state='pending')
            THEN 'awaiting_approval' ELSE 'completed' END, f.created
        FROM findings f WHERE f.key IN (SELECT key FROM eligible) AND NOT EXISTS(SELECT 1 FROM tasks t WHERE t.key=f.key AND t.run_id=f.run_id)
        ORDER BY updated DESC""")
    ]


def memory(db):
    results = []
    for row in db.execute("SELECT * FROM findings ORDER BY created DESC"):
        lead = json.loads(row["lead"])
        results.append(
            dict(row, lead=lead, files=[FILES[lead["project"]], "results.json"])
        )
    return results


def artifact(db, cfg, key, name):
    row = db.execute("SELECT lead FROM findings WHERE key=?", (key,)).fetchone()
    if not row or name not in ("results.json", FILES[json.loads(row[0])["project"]]):
        raise FileNotFoundError
    folder = cfg.home / "proof" / key
    target = folder / name
    if (
        target.resolve() != target
        or not target.is_file()
        or target.stat().st_size > 262144
    ):
        raise FileNotFoundError
    return dict(name=name, content=target.read_text(encoding="utf-8"))


def settings(db, cfg):
    from dotenv import dotenv_values

    path = env_path()
    env = dotenv_values(path, interpolate=False) if path.is_file() else {}
    keys = {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CUSTOM_API_KEY"}
    keys.update(m["api_key_env"] for m in roster(db) if m["api_key_env"])
    return dict(
        values={k: getattr(cfg, k) for k in LIMITS},
        bounds=LIMITS,
        credentials={k: bool(os.getenv(k)) for k in sorted(keys)},
        port=int(env.get("SO_PORT") or os.getenv("SO_PORT", "8765")),
        goals=[dict(name=g["name"], keywords=g["keywords"]) for g in cfg.goals]
        + [
            dict(name=r[0], keywords=[])
            for r in db.execute("SELECT DISTINCT goal FROM inputs")
            if r[0] not in {g["name"] for g in cfg.goals}
        ],
        board=cfg.board,
    )


def update(db, cfg, fields):
    if not fields or set(fields) - LIMITS.keys():
        raise ValueError("Invalid settings")
    values = {k: int(v[0]) for k, v in fields.items()}
    new = replace(cfg, **values)
    validate_limits(new)
    with write(db):
        db.executemany("INSERT OR REPLACE INTO settings VALUES(?,?)", values.items())
        if new.interval != cfg.interval:
            db.execute(
                """UPDATE scheduler SET next_run=coalesce(
                (SELECT max(ended) FROM runs)+?,0) WHERE failures=0""",
                (new.interval,),
            )
        brief(db, new)


def change_port(fields):
    from dotenv import set_key

    if set(fields) != {"SO_PORT"}:
        raise ValueError("Invalid environment setting")
    port = int(fields["SO_PORT"][0])
    path = env_path()
    if not 1024 <= port <= 65535 or path.is_symlink() or not path.is_file():
        raise ValueError("Invalid port or missing .env")
    set_key(str(path), "SO_PORT", str(port), quote_mode="never")


def read_api(db, cfg, path):
    cfg = effective(db, cfg)
    if path == "/api/models":
        sync(db, cfg)
        return dict(
            models=roster(db, output_tokens=cfg.output_tokens), events=events(db, 100)
        )
    if path == "/api/settings":
        return settings(db, cfg)
    if path == "/api/approvals":
        return list(queue(db, True))
    if path == "/api/memory":
        return memory(db)
    if path == "/api/tasks":
        return board(db)
    parts = path.strip("/").split("/")
    if len(parts) == 4 and parts[:2] == ["api", "artifacts"]:
        return artifact(db, cfg, *parts[2:])
    if (
        len(parts) == 3
        and parts[:2] == ["api", "sessions"]
        and parts[-1].isdigit()
        and len(parts[-1]) <= 18
    ):
        return activity(db, int(parts[2]))
    if path != "/api/state":
        raise FileNotFoundError
    snapshot = db.execute("SELECT * FROM brief").fetchone()
    cards = [
        dict(
            item,
            score=round(rate, 1) if rate is not None else None,
            review=r["tool"],
            goal=r["goal"],
            key=r["key"],
            note=r["note"],
            shortlisted=bool(r["picked"]),
            staged=bool(r["staged"]),
        )
        for rate, r, item in priorities(db, cfg)
    ]
    runs = [
        dict(row) for row in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 50")
    ]
    stats = status(db)
    live = (
        stats["daemon_state"] == "running"
        and time.time() - (stats["daemon_seen"] or 0) < 20
    )
    return dict(
        status=stats,
        online=live,
        has_sources=has_sources(db, cfg),
        runs=runs,
        activity=activity(db),
        brief=dict(snapshot) if snapshot else None,
        priorities=cards,
        interval=cfg.interval,
        max_tokens=cfg.max_tokens_per_day,
        max_cycles=cfg.max_cycles_per_day,
        models=roster(db, output_tokens=cfg.output_tokens),
    )
