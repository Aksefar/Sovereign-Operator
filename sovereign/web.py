"""Loopback cockpit. Only named assets and generated proof files can be read."""

import json
import secrets
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from . import api, gateway, memory, skills
from .cockpit import change_port, read_api, update
from .config import effective
from .inputs import submit
from .model_ui import change
from .operator import Operator
from .policy import decide
from .providers import CatalogError
from .store import connect
from .supervisor import ERRORS, Paused, background_cycle
from .tools import BROWSER_AGENT, ToolError

STATIC = Path(__file__).with_name("static")
PAGES = ("/", "/kanban", "/skills", "/approvals", "/settings", "/models", "/models/new")
ASSETS = {
    "/app.css": "text/css",
    "/workspace.js": "text/javascript",
    "/app.js": "text/javascript",
    "/icons.svg": "image/svg+xml",
    "/inter.woff2": "font/woff2",
    "/logo.svg": "image/svg+xml",
}


def server(cfg, port, stop=None):
    token = secrets.token_urlsafe(32)
    stop = stop or threading.Event()

    class Cockpit(ThreadingHTTPServer):
        operator: Operator
        listeners: list[threading.Thread]
        daemon_threads = False
        allow_reuse_address = True
        worker = None
        lock = threading.Lock()

        def run_cycle(self, db):
            with self.lock:
                if stop.is_set() or (self.worker and self.worker.is_alive()):
                    raise Paused("A cycle is running or stopping")
                run, self.worker = background_cycle(db, cfg, stop)
            return run

        def server_close(self):
            stop.set()
            if hasattr(self, "operator"):
                self.operator.close()
            super().server_close()
            if self.worker:
                self.worker.join()
            if hasattr(self, "listeners"):
                gateway.shutdown(stop, self.listeners)

    class Handler(BaseHTTPRequestHandler):
        server: Cockpit

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *args):
            # Polls are frequent. Do not retain operator URLs or form contents.
            pass

        def allowed(self):
            if BROWSER_AGENT in self.headers.get("User-Agent", ""):
                return False
            return self.headers.get("Host") in (
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            )

        def reply(self, code, content, kind="application/json"):
            if kind == "application/json":
                content = json.dumps(content).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header(
                "Cache-Control",
                "no-store"
                if kind.startswith(("text/html", "application/json", "image/jpeg"))
                else "no-cache",
            )
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; object-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            if self.path.startswith("/operator/trace/") and code == 200:
                self.send_header(
                    "Content-Disposition",
                    'attachment; filename="session-' + self.path.split("/")[-1] + '"',
                )
                self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            if not self.allowed():
                return self.send_error(403)
            try:
                if self.path in ASSETS:
                    return self.reply(
                        200, (STATIC / self.path[1:]).read_bytes(), ASSETS[self.path]
                    )
                if self.path in PAGES:
                    page = (
                        (STATIC / "index.html")
                        .read_bytes()
                        .replace(b"__TOKEN__", token.encode())
                    )
                    return self.reply(200, page, "text/html; charset=utf-8")
                with closing(connect(cfg, False)) as db:
                    if self.path.split("?", 1)[0] == "/operator/state":
                        return self.reply(
                            200, api.snapshot(db, self.server.operator, self.path)
                        )
                    if self.path.startswith("/operator/trace/"):
                        session, fmt = self.path.split("/")[-1].split(".")
                        if not session.isdecimal() or len(session) > 18:
                            raise FileNotFoundError
                        return self.reply(
                            200,
                            skills.timeline(db, int(session), fmt).encode(),
                            "application/octet-stream",
                        )
                    if self.path.startswith("/operator/skill/"):
                        return self.reply(
                            200, skills.detail(db, int(self.path.split("/")[-1]))
                        )
                    if self.path == "/operator/memory":
                        return self.reply(200, memory.entries(db))
                    if self.path.startswith("/operator/image/"):
                        row = db.execute(
                            "SELECT image FROM messages WHERE id=?",
                            (int(self.path.split("/")[-1]),),
                        ).fetchone()
                        if not row or not row[0]:
                            raise FileNotFoundError
                        return self.reply(200, row[0], "image/jpeg")
                    self.reply(200, read_api(db, cfg, self.path))
            except FileNotFoundError:
                self.reply(404, {"error": "Resource unavailable"})
            except ERRORS:
                self.reply(
                    400, {"error": "Unable to read data. Check your configuration."}
                )

        def do_POST(self):
            if (
                self.allowed()
                and self.path == "/bridge"
                and not self.headers.get("Origin")
            ):
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 2048:
                        raise ValueError
                    with closing(connect(cfg, False)) as db:
                        result = gateway.bridge(db, self.rfile.read(size), self.headers)
                    return self.reply(200, dict(status=result))
                except ERRORS:
                    return self.send_error(403)
            if (
                not self.allowed()
                or self.headers.get("Origin") != "http://" + self.headers["Host"]
            ):
                return self.send_error(403)
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                return self.send_error(400)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 32768:
                    return self.send_error(413)
                fields = parse_qs(
                    self.rfile.read(size).decode(),
                    strict_parsing=True,
                    keep_blank_values=self.path
                    in ("/operator/preferences", "/operator/card"),
                )
                if not secrets.compare_digest(fields.pop("token", [""])[0], token):
                    return self.send_error(403)
                with closing(connect(cfg, False)) as db:
                    current = effective(db, cfg)
                    if self.path.startswith("/operator/"):
                        return self.reply(
                            200,
                            api.action(
                                db, current, self.server.operator, self.path, fields
                            ),
                        )
                    if self.path == "/api/run":
                        return self.reply(202, {"run_id": self.server.run_cycle(db)})
                    if self.path == "/api/tasks":
                        key = submit(db, **{k: v[0] for k, v in fields.items()})
                        return self.reply(200, dict(key=key))
                    if self.path == "/api/settings":
                        update(db, current, fields)
                    elif self.path == "/api/environment":
                        change_port(fields)
                    elif self.path == "/decide":
                        decision = fields["decision"][0]
                        if decision not in ("approve", "reject"):
                            return self.send_error(400)
                        decide(db, current, fields["id"], decision == "approve")
                    elif self.path in (
                        "/models/add",
                        "/models/toggle",
                        "/models/limits",
                        "/models/test",
                        "/models/catalog",
                        "/models/cli-status",
                    ):
                        result = change(db, current, self.path, fields)
                        if result is not None:
                            return self.reply(200, result)
                    else:
                        return self.send_error(404)
            except (CatalogError, ToolError) as exc:
                return self.reply(400, {"error": str(exc)})
            except Paused as exc:
                return self.reply(409, {"error": str(exc)})
            except ERRORS:
                return self.reply(
                    400,
                    {
                        "error": "Invalid or stale submission. Check the fields and refresh."
                    },
                )
            if (
                self.path.startswith("/api/")
                or self.headers.get("Accept") == "application/json"
            ):
                return self.reply(200, {"ok": True})
            self.send_response(303)
            self.send_header("Location", "/" if self.path == "/decide" else "/models")
            self.end_headers()

    httpd = Cockpit(("127.0.0.1", port), Handler)
    httpd.operator = Operator(cfg)
    httpd.listeners = gateway.start(cfg, stop, httpd.operator)
    return httpd
