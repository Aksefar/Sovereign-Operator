"""One durable scheduler shared by daemon and manual cycles."""

import http.client
import json
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from functools import partial

from .briefing import brief, directive
from .builder import build, review_proof
from .config import effective
from .inputs import has_sources
from .policy import enqueue
from .registry import sync
from .router import infer
from .store import connect, day, sync_sources, usage, write
from .workers import analyze, assess_match, draft, hunt

LEASE = 300
ERRORS = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    OSError,
    RuntimeError,
    AttributeError,
    sqlite3.Error,
    subprocess.SubprocessError,
    http.client.HTTPException,
)


class Paused(RuntimeError):
    """The schedule, lease or daily guard prevented a cycle."""


def claim(db, cfg, scheduled):
    with write(db):
        now = time.time()
        state = db.execute("SELECT * FROM scheduler").fetchone()
        if db.execute("SELECT 1 FROM runs WHERE status='running'").fetchone():
            if now - (state["heartbeat"] or 0) < LEASE:
                raise Paused("Another cycle is running")
            db.execute(
                "UPDATE tasks SET state='failed',updated=? WHERE state IN ('running','queued')",
                (now,),
            )
            db.execute("""UPDATE routes SET outcome='interrupted'
                WHERE outcome='reserved' AND run_id IN (SELECT id FROM runs WHERE status='running')""")
            db.execute(
                "UPDATE runs SET status='interrupted',ended=? WHERE status='running'",
                (now,),
            )
        if (scheduled or state["failures"]) and now < state["next_run"]:
            raise Paused("Waiting for schedule or failure backoff")
        if usage(db, now)["cycles"] >= cfg.max_cycles_per_day:
            raise Paused("Daily cycle limit reached")
        db.execute(
            """INSERT INTO usage(day,cycles) VALUES(?,1)
             ON CONFLICT(day) DO UPDATE SET cycles=cycles+1""",
            (day(now),),
        )
        run = db.execute(
            "INSERT INTO runs(started,status) VALUES(?,'running')", (now,)
        ).lastrowid
        db.execute("UPDATE scheduler SET heartbeat=?", (now,))
        return run


def touch(db, run):
    if not db.execute(
        "SELECT 1 FROM runs WHERE id=? AND status='running'", (run,)
    ).fetchone():
        raise Paused("Lost worker lease")
    db.execute("UPDATE scheduler SET heartbeat=?", (time.time(),))


def finish(db, cfg, run, state, detail):
    with write(db):
        touch(db, run)
        now = time.time()
        db.execute(
            """UPDATE tasks SET state='failed',updated=? WHERE run_id=?
            AND state IN ('running','queued')""",
            (now, run),
        )
        failures = (
            db.execute("SELECT failures FROM scheduler").fetchone()[0] + 1
            if state == "failed"
            else 0
        )
        delay = min(3600, 5 * 2 ** min(10, failures - 1)) if failures else cfg.interval
        if state == "interrupted":
            delay = 0
        db.execute(
            "UPDATE scheduler SET next_run=?,failures=?", (now + delay, failures)
        )
        db.execute(
            "UPDATE runs SET status=?,ended=?,detail=? WHERE id=?",
            (state, now, detail, run),
        )
        return brief(db, cfg)


def cycle(db, cfg, scheduled=False, stop=None):
    cfg = effective(db, cfg)
    run = claim(db, cfg, scheduled)
    return execute(db, cfg, run, stop)


def execute(db, cfg, run, stop):
    """Continue a claimed cycle. The HTTP handler can return once the claim commits."""
    added = pending = 0
    state = "ok"
    try:
        # Goal -> matching leads -> analysis -> tested proof -> draft -> decisions.
        sync(db, cfg)
        ask = partial(infer, cfg, db, run=run, stop=stop)
        eligible, candidates = hunt(cfg, db)
        with write(db):
            touch(db, run)
            sync_sources(db, cfg, eligible)
            db.executemany(
                "INSERT INTO tasks VALUES(?,?,?,'queued',?)",
                [(run, key, lead["title"], time.time()) for key, _, lead in candidates],
            )
            brief(db, cfg)
        for key, goal, lead in candidates:
            if stop and stop.is_set():
                state = "interrupted"
                break
            with write(db):
                touch(db, run)
                db.execute(
                    "UPDATE tasks SET state='running',updated=? WHERE run_id=? AND key=?",
                    (time.time(), run, key),
                )
            lead = dict(lead, goal=goal)
            match = assess_match(lead, ask)
            note = analyze(lead, ask, match)
            proof = build(cfg, key, lead)
            if stop and stop.is_set():
                state = "interrupted"
                break
            with write(db):
                touch(db, run)
            suggestion = review_proof(cfg, proof, lead["project"], ask)
            if suggestion:
                note += " Unverified test idea — " + suggestion
            pitch = draft(lead, ask)
            next_step = directive(lead, note, ask)
            if next_step:
                note += " Suggested check (unverified) — " + next_step
            if stop and stop.is_set():
                state = "interrupted"
                break
            with write(db):
                touch(db, run)
                db.execute(
                    "INSERT INTO findings VALUES(?,?,?,?,?,?,?,?)",
                    (key, run, goal, json.dumps(lead), note, pitch, proof, time.time()),
                )
                enqueue(db, key, lead, note, pitch)
                db.execute(
                    "UPDATE tasks SET state='awaiting_approval',updated=? WHERE run_id=? AND key=?",
                    (time.time(), run, key),
                )
            added += 1
            pending += len(lead["actions"])
        detail = (
            f"{added} new finding{'s' if added != 1 else ''}, "
            f"{pending} new pending action{'s' if pending != 1 else ''}"
        )
        return detail + "\n" + finish(db, cfg, run, state, detail)
    except ERRORS as exc:
        finish(db, cfg, run, "failed", f"{type(exc).__name__} {str(exc)[:300]}")
        raise


def background_cycle(db, cfg, stop, *, scheduled=False):
    """Claim synchronously so competing requests see a busy worker immediately."""
    cfg = effective(db, cfg)
    run = claim(db, cfg, scheduled)

    def work():
        with closing(connect(cfg, False)) as worker_db:
            try:
                result = execute(worker_db, cfg, run, stop)
                print(result.splitlines()[0], flush=True)
            except ERRORS as exc:
                print(f"Cycle error — {exc}", file=sys.stderr, flush=True)

    thread = threading.Thread(target=work, name=f"cycle-{run}")
    thread.start()
    return run, thread


def daemon(db, cfg, stop):
    # Keep reporting liveness even when a provider takes longer than one poll.
    worker = None
    try:
        while not stop.is_set():
            try:
                db.execute(
                    "UPDATE scheduler SET daemon_seen=?,daemon_state='running'",
                    (time.time(),),
                )
                state = db.execute("SELECT next_run FROM scheduler").fetchone()
                if (
                    time.time() >= state[0]
                    and not (worker and worker.is_alive())
                    and has_sources(db, cfg)
                ):
                    _, worker = background_cycle(db, cfg, stop, scheduled=True)
            except Paused:
                pass
            except ERRORS as exc:
                print(f"Cycle error — {exc}", file=sys.stderr, flush=True)
            stop.wait(5)
    finally:
        stop.set()
        if worker:
            worker.join()
        db.execute(
            "UPDATE scheduler SET daemon_seen=?,daemon_state='stopped'", (time.time(),)
        )
