"""Desktop preferences. No environment secrets in the public snapshot."""

import json

from .store import write

DEFAULTS = dict(
    theme="system",
    read=True,
    execution=False,
    browser=False,
    headed=False,
    desktop=False,
    vision=False,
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
            elif value in ("true", "false"):
                value = value == "true"
            else:
                raise ValueError("Invalid permission")
            put(db, name, value)
