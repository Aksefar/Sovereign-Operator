"""Loopback-only desktop API, real SQLite and scripted provider streams."""

import json
import re
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from sovereign import approvals, phone
from sovereign.model_ui import setup
from sovereign.operator import message
from sovereign.preferences import preferences
from sovereign.registry import add
from sovereign.router import events, roster
from sovereign.store import connect
from sovereign.web import server
from tests.http_fixtures import endpoints, model
from tests.test_interfaces import WebClient, serving
from tests.test_operator import Workspace


class Chat(WebClient):
    populated = False

    def setUp(self):
        super().setUp()
        self.server = server(self.cfg, 0)
        self.host = self.enterContext(serving(self.server))

    def state(self):
        return self.get_json("/operator/state")

    def wait(self, condition):
        for _ in range(150):
            state = self.state()
            if condition(state):
                return state
            time.sleep(0.025)
        self.fail(f"Timed out: {state['messages']}")

    def submit(self, path, **kwargs):
        status, body = self.post("/operator/" + path, **kwargs)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_theme_new_and_restart(self):
        state = self.state()
        for key in ("messages", "pending", "models", "threads", "legacy"):
            self.assertEqual(state[key], [])
        self.assertEqual(state["preferences"]["theme"], "system")
        for choice in ("dark", "light"):
            self.submit("preferences", theme=choice)
            with closing(connect(self.cfg)) as db:
                self.assertEqual(preferences(db)["theme"], choice)
        self.assertEqual(self.post("/operator/preferences", theme="oops")[0], 400)
        self.assertEqual(self.post("/operator/chat", prompt="hello")[0], 400)
        self.assertEqual(self.state()["threads"], [])

    def test_presets_enabled_without_registry_fields_and_ollama_import(self):
        key = "fixture-secret"
        for provider in ("openai", "anthropic"):
            self.assertEqual(
                len(self.submit("model", provider=provider, api_key=key)["added"]), 1
            )
        with patch(
            "sovereign.providers.request",
            return_value={
                "models": [
                    {"name": "tiny:latest"},
                    {"name": "coder:7b"},
                    {"name": "tiny:latest"},
                ]
            },
        ) as request:
            self.assertEqual(
                len(self.submit("model", provider="ollama", discover="yes")["added"]), 2
            )
            self.assertEqual(
                request.call_args.args[:2], ("http://localhost:11434", "/api/tags")
            )
            self.assertEqual(
                self.submit("model", provider="ollama", discover="yes")["added"], []
            )
        self.assertNotIn(key, str(self.state()))
        self.assertNotIn(key, "".join(self.db.iterdump()))
        self.assertTrue(all(m["enabled"] for m in roster(self.db)))
        self.assertEqual(len(roster(self.db)), 4)

    def test_chat_routing_cap_and_http_failover(self):
        with endpoints() as (base, records):
            for spec in (
                model(base, "local", "fast", "ollama"),
                model(base, "spent", priority=12, daily_token_limit=1),
                model(base, "limited", priority=10),
                model(base, "quota", priority=8),
                model(base, "other", provider="anthropic"),
            ):
                add(self.db, spec)
            first = self.submit("chat", prompt="hi")
            self.wait(lambda s: not s["busy"])
            self.submit("chat", prompt="write code", **first)
            result = self.wait(lambda s: not s["busy"])
            self.assertEqual(
                [r[1] for r in records], ["local", "limited", "quota", "other"]
            )
            self.assertEqual(result["messages"][-1]["body"], "other fixture response")
            self.assertTrue(all(r[2]["stream"] for r in records))
            self.assertEqual(records[-1][2]["messages"][0]["content"], "hi")
            route = events(self.db)[0]
            self.assertEqual(route["tokens_used"], 25)
            self.assertIn("spent (exhausted)", route["fallback_chain_used"])
            self.assertEqual(self.one("SELECT tokens FROM usage"), 50)
            self.assertEqual(
                {r[0] for r in self.db.execute("SELECT last_error FROM model_health")},
                {"quota", "HTTP 429"},
            )

    def test_single_model_incremental_stream_then_resume_exact_call(self):
        release = threading.Event()
        records = []

        class Stream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                records.append(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def chunk(data):
                    self.wfile.write(b"data: " + json.dumps(data).encode() + b"\n\n")
                    self.wfile.flush()

                if len(records) == 1:
                    text = json.dumps(
                        dict(
                            tool="write",
                            args=dict(path="note.txt", text="approved text"),
                        )
                    )
                else:
                    chunk(dict(choices=[dict(delta=dict(content="File "))]))
                    release.wait(5)
                    text = "saved."
                chunk(dict(choices=[dict(delta=dict(content=text))]))
                chunk(
                    dict(choices=[], usage=dict(prompt_tokens=20, completion_tokens=10))
                )
                self.wfile.write(b"data: [DONE]\n\n")

        host = self.enterContext(serving(ThreadingHTTPServer(("127.0.0.1", 0), Stream)))
        setup(
            self.db,
            self.cfg,
            dict(
                provider="openai_compatible",
                base_url="http://" + host,
                model_name="single",
                capability_tier="fast",
            ),
        )
        self.submit("preferences", execution="true")
        self.submit("chat", prompt="write a file")
        pending = self.wait(lambda s: s["pending"])["pending"][0]
        self.assertFalse((self.cfg.home / "workspace/note.txt").exists())
        self.assertEqual(pending["tool"], "write")
        self.assertEqual(self.post("/operator/chat", prompt="second")[0], 400)
        try:
            self.submit("decide", decision="approve", id=pending["action_id"])
            self.assertEqual(
                self.post(
                    "/operator/decide", decision="approve", id=pending["action_id"]
                )[0],
                400,
            )
            self.wait(lambda s: s["messages"][-1]["body"] == "File " and s["busy"])
        finally:
            release.set()
        state = self.wait(lambda s: not s["busy"])
        self.assertEqual(state["messages"][-1]["body"], "File saved.")
        self.assertIn("Saved note.txt", records[-1]["messages"][-1]["content"])
        self.assertEqual(
            (self.cfg.home / "workspace/note.txt").read_text(), "approved text"
        )
        self.assertEqual(roster(self.db)[0]["tokens_used"], 60)

    def test_disable_reject_and_stop_never_execute(self):
        self.submit("preferences", execution="true")
        for choice in ("reject", "stop", "disable"):
            self.submit(
                "chat", tool="write", arguments=json.dumps(dict(path="x", text="no"))
            )
            aid = self.wait(lambda s: s["pending"])["pending"][0]["action_id"]
            if choice == "stop":
                self.submit("stop")
            elif choice == "disable":
                self.submit("preferences", execution="false")
                self.submit("decide", id=aid, decision="approve")
            else:
                self.submit("decide", id=aid, decision="reject")
            state = self.wait(lambda s: not s["busy"])
            self.assertFalse(state["pending"])
            self.assertFalse((self.cfg.home / "workspace/x").exists())
            self.assertEqual(
                self.post("/operator/decide", id=aid, decision="approve")[0], 400
            )

    def test_sms_poll_resumes_and_masks_secret(self):
        self.submit("preferences", execution="true")
        key = "private-sms-credential"
        self.submit(
            "phone",
            channel="sms",
            sid="AC" + "1" * 32,
            secret=key,
            number="+15555550101",
            recipient="+15555550102",
        )
        code = None

        def twilio(data, secret, body=None):
            nonlocal code
            if body is not None:
                if "action_id" in body:
                    code = re.search("APPROVE ([A-F0-9]+)", body)[1]
                return {"sid": "accepted"}
            return {
                "messages": [
                    {
                        "direction": "inbound",
                        "from": data["recipient"],
                        "to": data["number"],
                        "body": "APPROVE " + str(code),
                    }
                ]
            }

        with patch("sovereign.phone.twilio", side_effect=twilio):
            self.assertTrue(self.submit("test", channel="sms")["ok"])
            self.submit(
                "chat",
                tool="write",
                arguments=json.dumps(dict(path="test", text="result")),
            )
            result = self.wait(lambda s: not s["busy"])
        self.assertEqual((self.cfg.home / "workspace/test").read_text(), "result")
        self.assertEqual(result["messages"][-1]["via"], "sms")
        self.assertTrue(result["phone"]["sms"]["tested"])
        for secret in (key, code):
            self.assertNotIn(secret, str(result))
            self.assertNotIn(secret, "".join(self.db.iterdump()))

    def test_email_settings_delivery_and_reject(self):
        self.submit("preferences", execution="true")
        config = dict(
            channel="email",
            account="test@example.org",
            recipient="user@example.org",
            smtp="smtp.example.org",
            smtp_port=465,
            imap="imap.example.org",
            imap_port=993,
        )
        self.submit("phone", **config, secret="fixture-password")
        self.assertTrue(self.state()["phone"]["email"]["ready"])
        self.assertEqual(
            self.post(
                "/operator/phone", **(config | dict(smtp="different.example.org"))
            )[0],
            400,
        )
        with (
            patch("sovereign.phone.smtplib.SMTP_SSL") as smtp,
            patch("sovereign.phone.imaplib.IMAP4_SSL") as imap,
        ):

            def uid(command, *args):
                if command == "search":
                    return "OK", [b"1"]
                msg = smtp.return_value.__enter__.return_value.send_message.call_args.args[
                    0
                ]
                body = msg.get_content()
                answer = re.search("REJECT [A-F0-9]+", body)[0]
                return "OK", [
                    (b"", f"From: user@example.org\r\n\r\n{answer}\r\n".encode())
                ]

            imap.return_value.__enter__.return_value.uid.side_effect = uid
            self.submit(
                "chat",
                tool="write",
                arguments=json.dumps(dict(path="file", text="data")),
            )
            result = self.wait(lambda s: not s["busy"])
            self.assertEqual(result["messages"][-1]["via"], "email")
            self.assertEqual(result["messages"][-1]["state"], "rejected")
            self.assertFalse((self.cfg.home / "workspace/file").exists())
            self.assertNotIn("fixture-password", str(result))


class ReplyCodes(Workspace):
    populated = False

    def test_format_grammar_replay_and_expiry(self):
        self.db.execute("INSERT INTO conversations VALUES(1,'test',0)")
        for expired in [False, True]:
            mid = message(self.db, 1, "tool", "Pending")
            aid, code = approvals.request(self.db, mid, "high")
            text = approvals.alert(aid, "action", "high", code)
            for part in (aid, "action", "high", "APPROVE " + code, "REJECT " + code):
                self.assertIn(part, text)
            for invalid in (
                "yes",
                "APPROVE 123",
                "REJECT " + code + " ok",
                text,
                f"APPROVE {code}\nREJECT {code}",
            ):
                self.assertIsNone(approvals.parse_reply(invalid))
            self.assertEqual(
                approvals.parse_reply(f"reject {code.lower()}\r\n> quoted"),
                ("reject", code),
            )
            if expired:
                self.db.execute("UPDATE requests SET expires=0")
            self.assertFalse(
                approvals.reply(self.db, aid, "email", "APPROVE 000000000000")
            )
            self.assertEqual(
                approvals.reply(self.db, aid, "sms", "APPROVE " + code), not expired
            )
            self.assertFalse(approvals.reply(self.db, aid, "sms", "REJECT " + code))
        self.assertEqual(
            phone.mail_text(
                b"From: attacker@example.org\n\nAPPROVE AABBCCDDEEFF",
                "owner@example.org",
            ),
            "",
        )
        with patch(
            "sovereign.phone.twilio",
            return_value={
                "messages": [
                    {
                        "from": "wrong",
                        "to": "dest",
                        "direction": "inbound",
                        "body": "APPROVE AABBCCDDEEFF",
                    }
                ]
            },
        ):
            self.assertEqual(
                phone.inbox("sms", dict(recipient="owner", number="dest"), "secret"), []
            )


class Transport(WebClient):
    populated = False

    def test_stop_during_blocked_stream_never_dispatches(self):
        started = threading.Event()
        release = threading.Event()

        def blocked(*args):
            started.set()
            release.wait(5)
            return json.dumps(dict(tool="list", args={})), (1, 1)

        with (
            serving(server(self.cfg, 0)) as host,
            patch("sovereign.stream.receive", side_effect=blocked),
        ):
            self.host = host
            add(self.db, model("http://localhost:9000", "one"))
            try:
                self.assertEqual(
                    self.post("/operator/chat", prompt="list files")[0], 200
                )
                self.assertTrue(started.wait(2))
                self.assertEqual(self.post("/operator/stop")[0], 200)
                for _ in range(50):
                    if not self.get_json("/operator/state")["busy"]:
                        break
                    time.sleep(0.02)
                else:
                    self.fail("Stop blocked on the inference socket")
                self.assertEqual(events(self.db)[0]["outcome"], "interrupted")
                self.assertFalse((self.cfg.home / "workspace").exists())
            finally:
                release.set()

    def test_protocol_streams(self):
        from io import BytesIO

        from sovereign.stream import stream

        for provider, lines in [
            (
                "anthropic",
                [
                    "event: message_start",
                    'data: {"type":"message_start","message":{"usage":{"input_tokens":8}}}',
                    'data: {"type":"content_block_delta","delta":{"text":"Hello"}}',
                    'data: {"type":"content_block_delta","delta":{"text":" there"}}',
                    'data: {"type":"message_delta","usage":{"output_tokens":2}}',
                    'data: {"type":"message_stop"}',
                ],
            ),
            (
                "ollama",
                [
                    '{"message":{"content":"Hello"},"done":false}',
                    '{"message":{"content":" there"},"done":false}',
                    '{"message":{"content":""},"done":true,"prompt_eval_count":8,"eval_count":2}',
                ],
            ),
        ]:
            with patch("sovereign.stream.build_opener") as opener:
                opener.return_value.open.return_value = BytesIO(
                    "\n".join(lines).encode()
                )
                updates = []
                spec = model(
                    "http://localhost:9000", "one", provider=provider, api_key_env=""
                )
                result = stream(
                    spec,
                    "Instructions",
                    [dict(role="user", content="Hi")],
                    self.cfg,
                    updates.append,
                    threading.Event(),
                    b"jpeg",
                )
                self.assertEqual(updates, ["Hello", "Hello there"])
                self.assertEqual(result, ("Hello there", (8, 2)))
                req = opener.return_value.open.call_args.args[0]
                self.assertIn(b"anBlZw==", req.data)
