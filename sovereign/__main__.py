import argparse
import json
import os
import signal
import sys
import threading
from contextlib import closing

from . import approvals, gateway, kanban, skills
from .briefing import brief
from .config import effective, load, load_environment
from .inputs import ACTIONS, ESTIMATES, submit
from .policy import decide, queue
from .providers import check_model
from .registry import PROVIDERS, TASKS, TIERS, add, limits, sync, toggle
from .router import events, preview, roster
from .store import connect, status, write
from .supervisor import ERRORS, cycle, daemon
from .web import server


def serve(cfg, port, combined, stop):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")

    def schedule():
        with closing(connect(cfg, False)) as worker_db:
            daemon(worker_db, cfg, stop)

    worker = threading.Thread(target=schedule) if combined else None
    with server(cfg, port, stop) as httpd:
        if worker:
            worker.start()
        print(
            f"Sovereign Operator · http://127.0.0.1:{port}/ · Ctrl+C to stop",
            flush=True,
        )
        httpd.timeout = 0.25
        try:
            while not stop.is_set():
                if worker and not worker.is_alive():
                    raise RuntimeError("Daemon stopped unexpectedly")
                httpd.handle_request()
        finally:
            stop.set()
            if worker:
                worker.join()


def main():
    load_environment()
    parser = argparse.ArgumentParser(prog="python -m sovereign")
    parser.add_argument("--config", help="TOML settings file")
    parser.add_argument("--home", help="private state and evidence directory")
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("board")
    commands.add_parser("control").add_argument("command", nargs="+")
    export = commands.add_parser("trace")
    export.add_argument("session", type=int)
    export.add_argument("--format", choices=("json", "md"), default="json")
    for name in ("status", "run-once", "brief", "daemon"):
        commands.add_parser(name)
    commands.add_parser("queue").add_argument(
        "--all", action="store_true", help="include decided items"
    )
    for name in ("approve", "reject"):
        commands.add_parser(name).add_argument("ids", nargs="+")
    commands.add_parser("init", help="Initialize the workspace without running a cycle")
    for mode in ("start", "web", "desktop"):
        commands.add_parser(mode).add_argument(
            "--port", type=int, default=os.getenv("SO_PORT", "8765")
        )
    commands.add_parser("models", aliases=["list-models"])
    commands.add_parser("routes", help="Show recent routing decisions")
    model = commands.add_parser("add-model", help="Register a model in this workspace")
    model.add_argument("id")
    model.add_argument("--provider", choices=PROVIDERS, required=True)
    model.add_argument("--model-name", required=True)
    model.add_argument("--base-url", default="")
    model.add_argument("--provider-label", default="")
    model.add_argument("--api-key-env", default="")
    model.add_argument("--capability-tier", "--tier", choices=TIERS, default="balanced")
    model.add_argument("--strengths", default="", help="Comma-separated task types")
    model.add_argument("--priority", type=int, default=0)
    model.add_argument("--daily-token-limit", type=int, default=32000)
    model.add_argument("--rpm-limit", type=int, default=30)
    model.add_argument(
        "--enabled", action="store_true", help="Authorize inference and token use"
    )
    reader = commands.add_parser("test-model", help="Check the provider model catalog")
    reader.add_argument("id")
    edit = commands.add_parser("edit-limits")
    edit.add_argument("id")
    edit.add_argument("--daily-token-limit", type=int, required=True)
    edit.add_argument("--rpm-limit", type=int, required=True)
    task = commands.add_parser("add-task")
    for field in ("goal", "title", "step", "evidence"):
        task.add_argument("--" + field, required=True)
    task.add_argument("--kind", choices=("income", "portfolio"), required=True)
    task.add_argument("--action", choices=ACTIONS, required=True)
    for field in ESTIMATES:
        task.add_argument("--" + field, type=float)
    switch = commands.add_parser("toggle-model")
    switch.add_argument("id")
    switch.add_argument(
        "--enabled", action=argparse.BooleanOptionalAction, default=None
    )
    probe = commands.add_parser(
        "test-routing", help="Preview selection without a model call"
    )
    probe.add_argument("--task", choices=TASKS, required=True)
    probe.add_argument("--context-tokens", type=int, default=128)
    probe.add_argument("--depth", type=int, default=1)
    probe.add_argument("--retries", type=int, default=0)
    args = parser.parse_args()
    cfg = load(args.config, args.home)
    stop = threading.Event()
    if args.cmd in ("desktop", "start", "web", "daemon", "run-once"):
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
    with closing(connect(cfg)) as db:
        if args.cmd not in ("desktop", "start", "daemon", "web"):
            cfg = effective(db, cfg)
        if args.cmd in (
            "desktop",
            "init",
            "start",
            "web",
            "models",
            "list-models",
            "add-model",
            "toggle-model",
            "test-routing",
            "edit-limits",
            "test-model",
        ):
            sync(db, cfg)
        match args.cmd:
            case "models" | "list-models":
                print(json.dumps(roster(db, output_tokens=cfg.output_tokens), indent=2))
            case "routes":
                print(json.dumps(events(db), indent=2))
            case "add-model":
                spec = {
                    k: v
                    for k, v in vars(args).items()
                    if k not in ("config", "home", "cmd")
                }
                spec["strengths"] = [
                    s.strip() for s in args.strengths.split(",") if s.strip()
                ]
                print("Registered", add(db, spec))
            case "edit-limits":
                limits(db, args.id, args.daily_token_limit, args.rpm_limit)
                print("Updated", args.id)
            case "test-model":
                if not check_model(db, cfg, args.id):
                    raise ValueError(
                        "Endpoint reached. Model missing from returned catalog"
                    )
                print("Available in provider catalog", args.id)
            case "add-task":
                print(
                    submit(
                        db,
                        **{
                            k: v
                            for k, v in vars(args).items()
                            if k not in ("config", "home", "cmd")
                        },
                    )
                )
            case "toggle-model":
                print(
                    "Enabled" if toggle(db, args.id, args.enabled) else "Disabled",
                    args.id,
                )
            case "test-routing":
                print(
                    json.dumps(
                        preview(
                            db,
                            cfg,
                            args.task,
                            args.context_tokens,
                            args.depth,
                            args.retries,
                        ),
                        indent=2,
                    )
                )
            case "board":
                print(json.dumps(kanban.cards(db), indent=2))
            case "trace":
                print(skills.timeline(db, args.session, args.format))
            case "control":
                print(gateway.command(db, " ".join(args.command)))
            case "status":
                print(json.dumps(status(db), indent=2))
            case "queue":
                print(
                    json.dumps(
                        list(queue(db, args.all)) + approvals.pending(db), indent=2
                    )
                )
            case "approve" | "reject":
                if len(args.ids) == 1 and approvals.decide(db, args.ids[0], args.cmd):
                    print("Recorded", args.cmd, args.ids[0])
                else:
                    print("\n".join(decide(db, cfg, args.ids, args.cmd == "approve")))
            case "brief":
                with write(db):
                    body = brief(db, cfg)
                print(body)
            case "run-once":
                print(cycle(db, cfg, stop=stop))
            case "daemon":
                listeners = gateway.start(cfg, stop)
                try:
                    daemon(db, cfg, stop)
                finally:
                    gateway.shutdown(stop, listeners)
            case "init":
                print("SQLite initialized. No credentials required for offline mode.")
            case "desktop":
                if not 1 <= args.port <= 65535:
                    raise ValueError("Invalid port")
                from .desktop import launch

                launch(cfg, args.port, stop)
            case "web" | "start":
                serve(cfg, args.port, args.cmd == "start", stop)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except ERRORS as exc:
        sys.exit(f"Operator error — {exc}")
