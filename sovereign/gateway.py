"""Authenticated adapters converge on an idempotent SQLite command handler."""

import hashlib
import hmac
import os
import re
import threading
import time
from contextlib import closing

from . import approvals, kanban, phone
from .preferences import get, put
from .store import connect, write
from .tools import ToolError


def parse(text):
    reply = approvals.parse_reply(text)
    if reply:
        return reply
    lines = text.strip().splitlines()
    if not lines or any(
        line.strip() and not line.lstrip().startswith(">") for line in lines[1:]
    ):
        return None
    match = re.fullmatch(
        r"(STATUS|PAUSE|RESUME|TASK[ \t]+(.{1,240}))", lines[0].strip(), re.I | re.ASCII
    )
    if not match:
        return None
    return ("task", match[2].strip()) if match[2] else (match[1].lower(), "")


def command(db, text, via="cli", identity=None, channel_key=None):
    parsed = parse(text)
    if not parsed:
        raise ToolError("Invalid command.")
    action, value = parsed
    with write(db):
        if via in phone.FIELDS and (
            not get(db, "steering") or phone.config(db, via).get("key") != channel_key
        ):
            raise ToolError("Channel disconnected.")
        if identity:
            now = time.time()
            db.execute("DELETE FROM deliveries WHERE received<?", (now - 86400,))
            if not db.execute(
                "INSERT OR IGNORE INTO deliveries VALUES(?,?,?)", (via, identity, now)
            ).rowcount:
                return None
        if action in ("approve", "reject"):
            row = db.execute(
                "SELECT action_id FROM requests WHERE state='pending' AND digest=?",
                (approvals.digest(value),),
            ).fetchone()
            if row and approvals.decide(db, row[0], action, via, value):
                return "Approved" if action == "approve" else "Rejected"
            return "Code invalid or expired."
        if action == "task":
            return f"Backlog card #{kanban.create(db, value)} created."
        if action in ("pause", "resume"):
            put(db, "paused", action == "pause")
            if action == "pause":
                put(db, "stop_epoch", get(db, "stop_epoch", 0) + 1)
                approvals.cancel(db)
        state = "Paused" if get(db, "paused") else "Ready"
        total = db.execute("SELECT count(*) FROM cards WHERE state!='done'").fetchone()[
            0
        ]
        pending = (
            len(approvals.pending(db))
            + db.execute(
                "SELECT count(*) FROM actions JOIN eligible ON finding=key WHERE state='pending'"
            ).fetchone()[0]
        )
        return f"{state} · {total} open · {pending} pending approvals"


def bridge(db, body, headers):
    secret = os.getenv("SO_BRIDGE_SECRET", "")
    stamp = headers.get("X-Timestamp", "")
    signature = headers.get("X-Signature", "")
    if (
        len(secret) < 32
        or not re.fullmatch("[0-9]{10}", stamp)
        or abs(time.time() - int(stamp)) > 60
    ):
        raise PermissionError
    expected = hmac.new(
        secret.encode(), stamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        raise PermissionError
    return command(db, body.decode(), "bridge", expected)


def poll(db, channel, stop=None):
    data = phone.config(db, channel)
    secret = phone.credential(channel, data)
    if not secret or not get(db, "steering"):
        return
    since = max(
        time.time() - 600, get(db, "steering_since", 0), data.get("connected", 0)
    )
    for uid, received, text in sorted(
        phone.inbox(channel, data, secret, envelopes=True), key=lambda m: m[1]
    ):
        if stop and stop.is_set():
            return
        if not uid or not since <= received <= time.time() + 30:
            continue
        if approvals.parse_reply(text):
            # The live request poller owns single-use codes.
            continue
        if channel == "email":
            token = os.getenv("SO_STEERING_TOKEN", "")
            first, _, second = text.strip().partition("\n")
            if len(token) < 16 or not hmac.compare_digest(
                ("AUTH " + token).encode(), second.strip().encode()
            ):
                continue
            text = first
        if parse(text):
            result = command(db, text, channel, uid, data["key"])
            if result:
                phone.send(channel, data, secret, result)


def start(cfg, stop, operator=None):
    def listen(channel):
        with closing(connect(cfg, False)) as db:
            while not stop.is_set():
                try:
                    poll(db, channel, stop)
                except Exception:
                    data = phone.config(db, channel)
                    if data.get("key"):
                        phone.record(
                            db, channel, data, "Steering poll failed. Retrying…"
                        )
                stop.wait(10)

    def monitor():
        with closing(connect(cfg, False)) as db:
            while not stop.wait(0.1):
                with operator.lock:
                    if operator.thread and get(db, "stop_epoch", 0) != operator.epoch:
                        operator.stop.set()

    workers = [
        threading.Thread(
            target=listen, args=(channel,), daemon=True, name="steering-" + channel
        )
        for channel in phone.FIELDS
    ]
    if operator:
        workers.append(
            threading.Thread(target=monitor, daemon=True, name="operator-control")
        )
    for worker in workers:
        worker.start()
    return workers


def shutdown(stop, workers):
    """Let listeners close SQLite before their workspace is released."""
    stop.set()
    # Remote mail servers may still be responding. Bound total shutdown time.
    deadline = time.monotonic() + 2
    for worker in workers:
        worker.join(max(0, deadline - time.monotonic()))
