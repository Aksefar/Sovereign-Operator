"""Immutable workflows. Each replay uses the ordinary permission and verification path."""

import hashlib
import json
import os
import re
import time
from urllib.parse import urlsplit

from .memory import remember
from .preferences import DEFAULTS
from .privacy import MASK, clean_data
from .store import write
from .tools import ToolError, file_path, validate


def verify(home, name, args, output, image, expected=None):
    data = output.encode()
    kind = "output"
    if name == "write":
        path = file_path(home / "workspace", args["path"])
        data = args["text"].encode()
        if path.stat().st_size != len(data) or path.read_bytes() != data:
            raise ToolError("Write failed read-back verification.")
        kind = "file read-back"
    elif name in ("script", "shell"):
        # The command backend raises on a non-zero exit or timeout.
        kind = "exit 0 and output"
    elif name.startswith(("desktop.", "browser.")):
        if (
            not image
            or not image.startswith(b"\xff\xd8")
            or not image.endswith(b"\xff\xd9")
        ):
            raise ToolError("Missing screenshot receipt.")
        kind = "screenshot"
        data = image
    elif name == "service.get":
        kind = "HTTP success"
    digest = hashlib.sha256(data).hexdigest()
    if expected and expected != digest:
        raise ToolError(
            "Verification failed. The result differs from the recorded SHA-256."
        )
    return kind, digest


def scan(manifest, *, imported=True):
    if not isinstance(manifest, dict) or set(manifest) != {"name", "steps", "guards"}:
        raise ToolError("Expected name, steps and guards only.")
    name = manifest["name"]
    steps = manifest["steps"]
    guards = manifest["guards"]
    if not isinstance(name, str) or not re.fullmatch(r"[\w][\w .()-]{0,79}", name):
        raise ToolError("Use a short skill name without special characters.")
    if (
        not isinstance(guards, list)
        or len(guards) > 12
        or not all(
            isinstance(s, str) and s.isprintable() and len(s) <= 300 for s in guards
        )
    ):
        raise ToolError("Invalid checklist.")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise ToolError("A skill must have 1–12 checked steps.")
    if clean_data(manifest) != manifest or MASK in str(manifest):
        raise ToolError("Credentials cannot be recorded in skills.")
    for step in steps:
        if (
            not isinstance(step, dict)
            or set(step) != {"tool", "args", "sha256"}
            or not isinstance(step["sha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", step["sha256"])
        ):
            raise ToolError(
                "Each step requires a tool, exact arguments and SHA-256 check."
            )
        tool, args = step["tool"], step["args"]
        if imported and tool not in ("list", "read", "shell"):
            raise ToolError(
                "External skills may only inspect the workspace with read-only tools."
            )
        validate(
            tool,
            args,
            DEFAULTS | dict(execution=True, browser=True, services=True, desktop=True),
        )
    return manifest


def register_mcp(db, spec):
    if (
        not isinstance(spec, dict)
        or set(spec) != {"name", "url"}
        or not re.fullmatch(r"[\w-]{1,60}", spec["name"])
    ):
        raise ToolError("Only named HTTPS MCP endpoints are accepted.")
    url = spec["url"]
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.query
        or u.fragment
        or "\\" in url
        or not url.isprintable()
        or url not in os.getenv("SO_MCP_URLS", "").split(",")
        or clean_data(spec) != spec
    ):
        raise ToolError(
            "MCP endpoint must be credential-free and explicitly pinned in SO_MCP_URLS."
        )
    db.execute("INSERT INTO mcp_servers VALUES(?,?)", (spec["name"], url))


def catalog(db):
    return [
        dict(row)
        for row in db.execute("""SELECT id,name,version,parent,session,created,
        json_array_length(manifest,'$.steps') AS steps,json_array_length(manifest,'$.guards') AS guards
        FROM skills ORDER BY id DESC""")
    ]


def detail(db, sid):
    row = db.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone()
    if not row:
        raise ToolError("Unknown skill version.")
    return scan(json.loads(row["manifest"]), imported=row["session"] is None)


def save(db, manifest, session=None, parent=None):
    scan(manifest, imported=session is None)
    name = manifest["name"]
    with write(db):
        version = db.execute(
            "SELECT coalesce(max(version),0)+1 FROM skills WHERE name=?", (name,)
        ).fetchone()[0]
        if parent is None and version > 1:
            parent = db.execute(
                "SELECT id FROM skills WHERE name=? AND version=?", (name, version - 1)
            ).fetchone()[0]
        sid = db.execute(
            "INSERT INTO skills(name,version,parent,session,manifest,created) VALUES(?,?,?,?,?,?)",
            (name, version, parent, session, json.dumps(manifest), time.time()),
        ).lastrowid
        remember(
            db,
            "procedural_skills",
            name,
            f"v{version} · {len(manifest['steps'])} checked steps",
            f"skill:{sid}",
        )
    return sid


def record(db, session, name):
    turns = list(
        db.execute("SELECT * FROM turns WHERE session=? ORDER BY id", (session,))
    )
    if not turns or turns[-1]["state"] != "done":
        raise ToolError("Finish a verified tool turn before recording.")
    failure = next((t["id"] for t in reversed(turns) if t["state"] == "blocked"), 0)
    rows = db.execute(
        """SELECT m.tool,m.arguments,c.digest FROM checks c JOIN messages m ON c.message=m.id
        JOIN turns t ON t.id=c.trace WHERE t.session=? AND t.id>? AND t.state='done' ORDER BY c.message""",
        (session, failure),
    )
    steps = [
        dict(tool=r["tool"], args=json.loads(r["arguments"]), sha256=r["digest"])
        for r in rows
    ]
    guards = []
    if failure:
        missed = db.execute(
            """SELECT tool,body FROM messages WHERE conversation=? AND id>? AND id<
            (SELECT min(id) FROM turns WHERE session=? AND id>?) AND tool IS NOT NULL ORDER BY id DESC LIMIT 1""",
            (session, failure, session, failure),
        ).fetchone()
        if missed:
            first = steps[0]
            reason = missed["body"]
            if "FileNotFoundError" in reason:
                check = "Check the workspace file exists and is readable."
            elif "Declined" in reason or "Stopped" in reason:
                check = (
                    "Review the target and obtain fresh consent for sensitive steps."
                )
            elif "Verification failed" in reason:
                check = "Check for input drift and review the new baseline."
            else:
                check = "Recheck the target and current permissions."
            guards.append(
                f"After {missed[0]} failed in turn {failure}, {check[0].lower() + check[1:]}"
            )
            guards.append(
                f"Verify {first['tool']} against {first['sha256']} before continuing."
            )
    return save(db, dict(name=name, steps=steps, guards=guards), session)


def fork(db, sid, name):
    manifest = detail(db, sid)
    row = db.execute("SELECT session FROM skills WHERE id=?", (sid,)).fetchone()
    return save(db, manifest | dict(name=name), row["session"], sid)


def timeline(db, session, format):
    if not db.execute("SELECT 1 FROM conversations WHERE id=?", (session,)).fetchone():
        raise FileNotFoundError
    events = []
    for r in db.execute(
        """SELECT m.id,m.created,m.role,m.body,m.model,m.tool,m.arguments,m.active,
        m.image IS NOT NULL AS shot,r.state,r.via,r.decided,c.kind,c.digest,c.checked,t.skill
        FROM messages m LEFT JOIN requests r ON m.id=r.message LEFT JOIN checks c ON c.message=m.id
        LEFT JOIN turns t ON t.id=m.id WHERE m.conversation=? ORDER BY m.id""",
        (session,),
    ):
        mid = r["id"]

        def event(kind, at=None, mid=mid, created=r["created"], **data):
            events.append(dict(message=mid, at=at or created, event=kind, **data))

        if r["role"] == "user":
            event("prompt", text=r["body"], skill=r["skill"])
            continue
        if r["model"]:
            event("model", name=r["model"])
        if r["tool"]:
            event("tool", name=r["tool"], args=json.loads(r["arguments"]))
            if r["state"]:
                event("approval", r["decided"], state=r["state"], via=r["via"])
            if r["shot"]:
                event("screenshot", r["checked"], local=f"/operator/image/{mid}")
            event(
                "verification",
                r["checked"],
                result="passed"
                if r["digest"]
                else "pending"
                if r["active"]
                else "failed",
                check=r["kind"],
                sha256=r["digest"],
                output=r["body"],
            )
        else:
            event(r["role"], text=r["body"])
    events = clean_data(events)
    if format == "json":
        return json.dumps(
            dict(session=session, timeline=events), indent=2, ensure_ascii=False
        )
    if format != "md":
        raise ValueError("Unsupported export")
    lines = [f"# Session {session}"]
    for entry in events:
        lines.extend(["", f"## {entry['message']} · {entry['event']}", ""])
        lines.extend(
            "    " + line
            for line in json.dumps(entry, indent=2, ensure_ascii=False).splitlines()
        )
    return "\n".join(lines) + "\n"
