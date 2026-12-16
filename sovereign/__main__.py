import argparse
import json
import signal
import sys
import threading
from contextlib import closing

from .briefing import brief
from .config import load
from .policy import decide, queue
from .registry import PROVIDERS, TASKS, TIERS, add, sync, toggle
from .router import events, preview, roster
from .store import connect, status, write
from .supervisor import ERRORS, cycle, daemon
from .web import server


def main():
    parser = argparse.ArgumentParser(prog="python -m sovereign")
    parser.add_argument("--config", help="TOML settings file")
    parser.add_argument("--home", help="private state and evidence directory")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("status", "run-once", "brief", "daemon"):
        commands.add_parser(name)
    commands.add_parser("queue").add_argument(
        "--all", action="store_true", help="include decided items"
    )
    for name in ("approve", "reject"):
        commands.add_parser(name).add_argument("ids", nargs="+")
    commands.add_parser("web").add_argument("--port", type=int, default=8765)
    commands.add_parser("models", aliases=["list-models"])
    commands.add_parser("routes", help="Show recent routing decisions")
    model = commands.add_parser("add-model", help="Register a model in this workspace")
    model.add_argument("id")
    model.add_argument("--provider", choices=PROVIDERS, required=True)
    model.add_argument("--model-name", required=True)
    model.add_argument("--base-url", default="")
    model.add_argument("--api-key-env", default="")
    model.add_argument("--capability-tier", "--tier", choices=TIERS, default="balanced")
    model.add_argument("--strengths", default="", help="Comma-separated task types")
    model.add_argument("--priority", type=int, default=0)
    model.add_argument("--daily-token-limit", type=int, default=32000)
    model.add_argument("--rpm-limit", type=int, default=30)
    model.add_argument(
        "--enabled", action="store_true", help="Authorize inference and token use"
    )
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
    if args.cmd in ("web", "daemon", "run-once"):
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
    with closing(connect(cfg)) as db:
        if args.cmd in (
            "models",
            "list-models",
            "add-model",
            "toggle-model",
            "test-routing",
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
            case "status":
                print(json.dumps(status(db), indent=2))
            case "queue":
                print(json.dumps(list(queue(db, args.all)), indent=2))
            case "approve" | "reject":
                print("\n".join(decide(db, cfg, args.ids, args.cmd == "approve")))
            case "brief":
                with write(db):
                    body = brief(db, cfg)
                print(body)
            case "run-once":
                print(cycle(db, cfg, stop=stop))
            case "daemon":
                daemon(db, cfg, stop)
            case "web":
                if not 1 <= args.port <= 65535:
                    raise ValueError("Invalid port")
                with server(cfg, args.port) as httpd:
                    print(f"Dashboard on loopback port {args.port}", flush=True)
                    httpd.timeout = 0.5
                    while not stop.is_set():
                        httpd.handle_request()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except ERRORS as exc:
        sys.exit(f"Operator error — {exc}")
