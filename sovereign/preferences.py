"""Desktop preferences. No environment secrets in the public snapshot."""

import json

from .memory import remember
from .store import write

DEFAULTS = dict(
    theme="system",
    read=True,
    execution=False,
    browser=False,
    headed=False,
    desktop=False,
    backend="local_desktop",
    apps="",
    hosts="",
    services=False,
    steering=False,
)


def get(db, name, default=None):
    row = db.execute("SELECT value FROM preferences WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, name, value):
    db.execute(
        "INSERT OR REPLACE INTO preferences VALUES(?,?)", (name, json.dumps(value))
    )


def preferences(db):
    return {key: get(db, key, value) for key, value in DEFAULTS.items()}


def configure(db, fields):
    if not fields or fields.keys() - DEFAULTS.keys():
        raise ValueError("Unknown settings")
    with write(db):
        for name, value in fields.items():
            if name == "theme":
                if value not in ("light", "dark", "system"):
                    raise ValueError("Invalid theme")
            elif name == "backend":
                if value not in ("local_desktop", "sandbox_workspace"):
                    raise ValueError("Invalid backend")
            elif name in ("apps", "hosts"):
                if len(value) > 1024 or any(c in value for c in "/\\*;"):
                    raise ValueError("Use exact app names or hosts")
                value = ", ".join(
                    dict.fromkeys(
                        v.strip().casefold() for v in value.split(",") if v.strip()
                    )
                )
            elif value in ("true", "false"):
                value = value == "true"
            else:
                raise ValueError("Invalid permission")
            if name == "steering" and value and not get(db, "steering"):
                import time

                put(db, "steering_since", time.time())
            put(db, name, value)
            remember(db, "preferences", name, str(value), "settings")
