"""Desktop API. The browser never supplies a tier, a risk label or an approval code."""

import json
from urllib.parse import parse_qs, urlsplit

from . import approvals, gateway, kanban, memory, model_ui, phone, skills
from .operator import transcript
from .policy import queue
from .preferences import configure, get, preferences
from .privacy import clean_data
from .router import roster
from .store import write
from .tools import TOOLS, ToolError


def snapshot(db, operator, path):
    query = parse_qs(urlsplit(path).query)
    threads = [
        dict(row)
        for row in db.execute("SELECT * FROM conversations ORDER BY updated DESC")
    ]
    selected = int(query.get("thread", [threads[0]["id"] if threads else 0])[0])
    pending = approvals.pending(db)
    legacy = list(queue(db))
    return dict(
        preferences=preferences(db),
        paused=bool(get(db, "paused")),
        cards=kanban.cards(db),
        approved=[
            dict(row)
            for row in db.execute(
                "SELECT action_id,proposed_action,outcome FROM actions WHERE state='approved' ORDER BY decided DESC"
            )
        ],
        skills=skills.catalog(db),
        servers=[
            dict(row) for row in db.execute("SELECT * FROM mcp_servers ORDER BY name")
        ],
        phone=phone.snapshot(db),
        pending=pending,
        legacy=legacy,
        threads=clean_data(threads),
        thread=selected,
        messages=transcript(db, selected),
        busy=operator.thread,
        models=roster(db),
        tools=TOOLS,
        workspace=str(operator.cfg.home / "workspace"),
    )


def action(db, cfg, operator, path, fields):
    data = {k: v[0] for k, v in fields.items()}
    if path == "/operator/chat":
        call = None
        if data.get("tool"):
            call = (data["tool"], json.loads(data["arguments"]))
        thread = operator.start(
            db, data.get("prompt", ""), int(data.get("thread") or 0), call
        )
        return dict(thread=thread)
    if path == "/operator/stop":
        operator.emergency()
    elif path == "/operator/control" and data["command"] in ("PAUSE", "RESUME"):
        return dict(status=gateway.command(db, data["command"], "desktop"))
    elif path == "/operator/card":
        if data.get("action") == "run":
            card = kanban.get_card(db, int(data["id"]))
            if float(data["updated"]) != card["updated"]:
                raise ToolError("Card changed. Reopen it before running.")
            return dict(thread=operator.start(db, card["title"], card=card))
        return dict(id=kanban.change(db, data))
    elif path == "/operator/skill":
        match data["action"]:
            case "record":
                return dict(id=skills.record(db, int(data["session"]), data["name"]))
            case "fork":
                return dict(id=skills.fork(db, int(data["id"]), data["name"]))
            case "replay":
                return dict(
                    thread=operator.start(
                        db,
                        "",
                        skill=int(data["id"]),
                        summarize=data.get("summarize") == "on",
                    )
                )
            case "import":
                return dict(id=skills.save(db, json.loads(data["manifest"])))
            case "mcp":
                skills.register_mcp(db, json.loads(data["manifest"]))
            case _:
                raise ToolError("Unknown skill action.")
    elif path == "/operator/memory":
        if not data["subject"].strip() or not data["body"].strip():
            raise ToolError("Enter both a subject and a note.")
        with write(db):
            memory.remember(
                db,
                "entities_facts",
                data["subject"][:120],
                data["body"],
                "operator note",
                float(data["confidence"]),
            )
    elif path == "/operator/decide":
        if not approvals.decide(db, data["id"], data["decision"]):
            raise ToolError("Request expired or already decided.")
    elif path == "/operator/preferences":
        configure(db, data)
    elif path == "/operator/phone":
        phone.configure(db, data)
    elif path == "/operator/test":
        return phone.test_alert(db, data["channel"])
    elif path == "/operator/model":
        return model_ui.setup(db, cfg, data)
    else:
        raise ValueError("Invalid request")
    return dict(ok=True)
