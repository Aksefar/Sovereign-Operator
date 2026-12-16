import argparse
import json
import signal
import sys
import threading
from contextlib import closing

from .briefing import brief
from .config import load
from .policy import decide, queue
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
    args = parser.parse_args()
    cfg = load(args.config, args.home)
    stop = threading.Event()
    if args.cmd in ("web", "daemon", "run-once"):
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
    with closing(connect(cfg)) as db:
        match args.cmd:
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
