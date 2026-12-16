import json
import time

from .policy import autopilot
from .workers import score


@autopilot
def brief(db, cfg):
    """Refresh the snapshot in the caller's write transaction."""
    ranked = priorities(db, cfg)
    if not ranked:
        db.execute("DELETE FROM brief")
        return ""
    lines = ["What To Do Next"]
    for index, (rate, row, item) in enumerate(ranked, 1):
        context = []
        if "minutes" in item:
            context.append(f"{item['minutes']:g} min")
        if rate is not None:
            context.append(f"{rate:.1f} weighted units/hour")
        if row["picked"]:
            context.append("Shortlisted")
        if row["staged"]:
            context.append("Draft staged privately")
        context.append(f"Review {row['tool']} · {row['action_id']}")
        lines.extend(
            [
                "",
                f"{index}. {item['title']}  ·  {row['goal']}",
                "   " + " · ".join(context),
                "   " + row["note"],
                "   Evidence — " + item["evidence"],
                "   Local proof — " + row["proof"],
            ]
        )
    body = "\n".join(lines)
    db.execute("INSERT OR REPLACE INTO brief VALUES(1,?,?)", (time.time(), body))
    return body


@autopilot
def directive(lead, note, ask):
    return ask(
        "reasoning",
        "Recommend a concrete local verification step before any commitment. One sentence.",
        dict(title=lead["title"], analysis=note[:1800]),
        depth=4,
    )


def priorities(db, cfg):
    rows = db.execute("""SELECT f.*, a.action_id,a.tool, s.finding AS picked, d.finding AS staged
        FROM findings f JOIN eligible ON eligible.key=f.key JOIN goals g ON f.goal=g.name
        JOIN actions a ON a.rowid=(SELECT min(rowid) FROM actions WHERE finding=f.key AND state='pending')
        LEFT JOIN shortlist s ON f.key=s.finding LEFT JOIN staged d ON f.key=d.finding
        WHERE g.active AND NOT EXISTS(SELECT 1 FROM actions WHERE finding=f.key AND tool='shortlist' AND state='rejected')
        ORDER BY f.created DESC""")
    ranked = []
    for r in rows:
        lead = json.loads(r["lead"])
        ranked.append((score(cfg, lead), r, lead))
    ranked.sort(key=lambda x: -1 if x[0] is None else x[0], reverse=True)
    return ranked[:10]
