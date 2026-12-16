import json
import time

from .policy import autopilot
from .workers import score


@autopilot
def brief(db, cfg):
    """Refresh the snapshot in the caller's write transaction."""
    ranked = priorities(db, cfg)
    lines = [
        "What To Do Next",
        "Estimates only. Verify legality, consent, source and eligibility first. "
        "Discard anything unverifiable. No automatic external actions.",
    ]
    for index, (rate, row, item) in enumerate(ranked, 1):
        next_step = (
            "Shortlisted"
            if row["picked"]
            else f"Review shortlist action {row['action_id']}"
        )
        if row["staged"]:
            next_step += " · Draft staged privately"
        lines.extend(
            [
                "",
                f"{index}. {item['title']}  ·  {row['goal']}",
                f"   {item['minutes']} min  ·  {rate:.1f} weighted units/hour  ·  {next_step}",
                "   " + item["step"],
                "   " + row["note"],
                "   Evidence — " + item["evidence"],
                "   Local proof — " + row["proof"],
            ]
        )
    if not ranked:
        lines.append(
            "No active candidates. Check your goals and sources or run a discovery cycle."
        )
    body = "\n".join(lines)
    db.execute("INSERT OR REPLACE INTO brief VALUES(1,?,?)", (time.time(), body))
    return body


@autopilot
def directive(lead, note, ask):
    return ask(
        "reasoning",
        "Recommend a concrete local verification step before any commitment. One sentence.",
        dict(title=lead["title"], minutes=lead["minutes"], analysis=note[:1800]),
        depth=4,
    )


def priorities(db, cfg):
    rows = db.execute("""SELECT f.*, a.action_id, a.state, s.finding AS picked, d.finding AS staged
        FROM findings f JOIN eligible ON eligible.key=f.key JOIN goals g ON f.goal=g.name
        JOIN actions a ON f.key=a.finding AND a.tool='shortlist'
        LEFT JOIN shortlist s ON f.key=s.finding LEFT JOIN staged d ON f.key=d.finding
        WHERE g.active AND a.state!='rejected' ORDER BY f.created DESC""")
    ranked = []
    for r in rows:
        lead = json.loads(r["lead"])
        ranked.append((score(cfg, lead), r, lead))
    ranked.sort(key=lambda x: x[0], reverse=True)
    return ranked[:10]
