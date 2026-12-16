"""Loopback-only dashboard. No remote assets, JavaScript or GET mutations."""

import secrets
from contextlib import closing
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from .model_ui import change, render_models
from .policy import Tier, decide, queue
from .store import connect, status
from .supervisor import ERRORS

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f3f5f2;color:#182c30;font:16px/1.5 system-ui,sans-serif}
header{background:#112e31;color:white;border-bottom:4px solid #61d9af}
main,header div{max-width:1180px;margin:auto;padding:24px}
header div,nav,footer{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px}
h1,h2,h3,p{margin:0 0 12px}h1{font-size:22px;margin:0}h2{font-size:24px;letter-spacing:-.7px}
small,.tag{font:600 12px monospace;letter-spacing:.04em}
header small{color:#8de5cb}a{color:#08685d;font-weight:600}
nav{margin-bottom:20px}
section{display:grid;grid-template-columns:1fr 1fr;gap:24px}
article{background:white;border:1px solid #d5dfda;border-radius:12px;padding:20px;margin-bottom:14px;overflow-wrap:anywhere}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;margin:0}
section>div{min-width:0}
.tag{display:inline-block;background:#e3f6ed;color:#135846;padding:5px 8px;border-radius:5px;margin-bottom:10px}
.high{background:#ffe9ce;color:#8f4606}
summary{cursor:pointer;color:#285d61}
footer{justify-content:flex-start;margin-top:16px}
button{border:none;background:#0b695f;color:white;font:600 14px system-ui;padding:10px 15px;border-radius:7px;cursor:pointer}
button[value=reject]{background:#f5eaea;color:#942a2a}
button:hover{filter:brightness(.88)}
details p,small{color:#526367}details p{margin:8px 0}
@media(max-width:850px){section{display:block}main,header div{padding:14px}}
"""


def stamp(ts):
    return (
        datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if ts
        else "never"
    )


def card(a, token):
    human = a["tier"] == Tier.HUMAN
    aid = escape(a["action_id"])
    label = "Acknowledge for manual review" if human else "Approve"
    if a["state"] == "pending":
        controls = f"""<form method="post" action="/decide"><footer>
        <input type="hidden" name="token" value="{token}">
        <input type="hidden" name="id" value="{aid}">
        <button name="decision" value="approve">{label}</button>
        <button name="decision" value="reject">Reject</button></footer></form>"""
    else:
        controls = f"<footer>{escape(a['state'])} · {escape(a['outcome'])}</footer>"
    return f"""<article><span class="tag {"high" if human else ""}">{escape(a["tier"])}</span>
    <p><small>{aid} · {escape(a["risk_level"])} risk · reversible {str(a["reversible"]).lower()}</small></p>
    <pre>{escape(a["proposed_action"])}</pre>
    <details><summary>Rationale &amp; source</summary><p>{escape(a["rationale"])}</p>
    <p>{escape(a["source_evidence"])}</p></details>
    <small>{escape(a["recommended_decision"])}</small>{controls}</article>"""


def render(db, token, history):
    stats = status(db)
    snapshot = db.execute("SELECT * FROM brief").fetchone()
    body = (
        snapshot["body"].partition("\n")[2]
        if snapshot
        else "Run a discovery cycle to generate a brief."
    )
    cards = "".join(
        card(a, token)
        for a in queue(db, history)
        if not history or a["state"] != "pending"
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Sovereign Operator</title><style>{STYLE}</style>
    <header><div><h1>Sovereign Operator</h1><small>LOCAL WORKSPACE / HUMAN REVIEW</small></div></header>
    <main><nav><span>Last worker heartbeat · {stamp(stats["heartbeat"])}</span>
    <a href="/">Pending ({stats["pending"]})</a><a href="/history">Decision history</a><a href="/models">Models &amp; routing</a></nav>
    <section><div><h2>What To Do Next</h2><article><p><small>BRIEF / {stamp(snapshot["created"] if snapshot else None)}</small></p>
    <pre>{escape(body)}</pre></article></div>
    <div><h2>{"Decision history" if history else "Approval queue"}</h2>
    <p>Human-only actions always stay manual. Nothing is sent.</p>
    {cards or "<article>No items here.</article>"}</div></section></main></html>"""


def server(cfg, port):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def allowed(self):
            return self.headers.get("Host") in (
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            )

        def do_GET(self):
            if not self.allowed():
                return self.send_error(403)
            if self.path not in ("/", "/history", "/models", "/models/new"):
                return self.send_error(404)
            with closing(connect(cfg, False)) as db:
                if self.path.startswith("/models"):
                    try:
                        page = render_models(
                            db, cfg, token, self.path == "/models/new", STYLE, stamp
                        ).encode()
                    except ERRORS:
                        return self.send_error(400, "Check the model configuration")
                else:
                    page = render(db, token, self.path == "/history").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if self.path == "/models":
                self.send_header("Refresh", "15")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self):
            if (
                not self.allowed()
                or self.headers.get("Origin") != "http://" + self.headers["Host"]
            ):
                return self.send_error(403)
            if (
                self.path not in ("/decide", "/models/add", "/models/toggle")
                or self.headers.get_content_type()
                != "application/x-www-form-urlencoded"
            ):
                return self.send_error(400)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8192:
                    return self.send_error(413)
                fields = parse_qs(self.rfile.read(size).decode(), strict_parsing=True)
                if not secrets.compare_digest(fields["token"][0], token):
                    return self.send_error(403)
                with closing(connect(cfg, False)) as db:
                    if self.path == "/decide":
                        decision = fields["decision"][0]
                        if decision not in ("approve", "reject"):
                            return self.send_error(400)
                        decide(db, cfg, fields["id"], decision == "approve")
                    else:
                        change(db, cfg, self.path, fields)
            except ERRORS:
                return self.send_error(
                    400,
                    "Invalid or stale submission. Check model ID, URL, key binding and fields.",
                )
            self.send_response(303)
            self.send_header("Location", "/" if self.path == "/decide" else "/models")
            self.end_headers()

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
