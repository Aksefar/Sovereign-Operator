"""Desktop API. The browser never supplies a tier, a risk label or an approval code."""

import json
from urllib.parse import parse_qs, urlsplit

from . import approvals, model_ui, phone
from .operator import transcript
from .policy import queue
from .preferences import configure, preferences
from .router import roster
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
        phone=phone.snapshot(db),
        pending=pending,
        legacy=legacy,
        threads=threads,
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
        operator.halt()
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
