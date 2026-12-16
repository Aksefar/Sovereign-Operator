import http.client
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import urlencode

from sovereign.policy import decide, queue
from sovereign.store import status
from sovereign.supervisor import cycle
from sovereign.web import server
from tests.test_operator import ROOT, Workspace


@contextmanager
def serving(httpd):
    with httpd:
        thread = threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            thread.join(3)


class Inference(Workspace):
    def setUp(self):
        super().setUp()
        self.requests = []

        class MockChat(BaseHTTPRequestHandler):
            def do_POST(handler):
                obj = json.loads(
                    handler.rfile.read(int(handler.headers["Content-Length"]))
                )
                self.requests.append((handler.path, obj))
                response = {"message": {"content": "Local " + obj["model"]}}
                if handler.path == "/v1/chat/completions":
                    response = {"choices": [response]}
                handler.send_response(200)
                handler.end_headers()
                handler.wfile.write(json.dumps(response).encode())

        self.host = self.enterContext(
            serving(ThreadingHTTPServer(("127.0.0.1", 0), MockChat))
        )
        self.cfg = replace(
            self.cfg,
            endpoint="http://" + self.host,
            provider="ollama",
            fast_model="fast",
            heavy_model="heavy",
            max_new_per_cycle=1,
        )

    def test_both_protocols_and_routing(self):
        for provider, path in [
            ("ollama", "/api/chat"),
            ("openai", "/v1/chat/completions"),
        ]:
            self.requests.clear()
            cycle(self.db, replace(self.cfg, provider=provider))
            self.assertEqual([p for p, _ in self.requests], [path] * 5)
            self.assertEqual(
                [b["model"] for _, b in self.requests],
                [
                    self.cfg.fast_model,
                    self.cfg.heavy_model,
                    self.cfg.fast_model,
                    self.cfg.fast_model,
                    self.cfg.heavy_model,
                ],
            )
            for _, payload in self.requests:
                self.assertFalse(payload["stream"])
                cap = (
                    payload["options"]["num_predict"]
                    if provider == "ollama"
                    else payload["max_tokens"]
                )
                self.assertEqual(cap, self.cfg.output_tokens)
            note, draft = self.db.execute(
                "SELECT note,draft FROM findings ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            self.assertIn(self.cfg.heavy_model, note)
            self.assertIn(self.cfg.fast_model, draft)
        self.assertEqual(status(self.db)["usage"]["calls"], 10)

    def test_daily_reservations_fallback_and_replay(self):
        cycle(self.db, replace(self.cfg, max_tokens_per_day=1))
        self.assertFalse(self.requests)
        cycle(self.db, replace(self.cfg, max_calls_per_day=1))
        self.assertEqual(len(self.requests), 1)
        self.assertGreater(
            status(self.db)["usage"]["budget_debit"], self.cfg.output_tokens
        )
        cycle(self.db, replace(self.cfg, max_calls_per_day=1))
        cycle(self.db, self.cfg)
        self.assertEqual(len(self.requests), 1)

    def test_connection_failure_is_charged(self):
        with patch("http.client.HTTPConnection.request", side_effect=TimeoutError):
            result = cycle(self.db, self.cfg)
        self.assertIn("What To Do Next", result)
        self.assertEqual(status(self.db)["usage"]["calls"], 2)
        self.assertGreater(
            status(self.db)["usage"]["budget_debit"], 2 * self.cfg.output_tokens
        )
        self.assertEqual(
            self.one(
                "SELECT count(*) FROM model_health WHERE last_error='TimeoutError'"
            ),
            2,
        )
        self.assertEqual(status(self.db)["failures"], 0)
        self.assertEqual(status(self.db)["pending"], 3)


class Listings(Workspace):
    def test_read_only_board_job_deduplication(self):
        path = self.cfg.home / "local.json"
        path.write_text("[]")
        cfg = replace(self.cfg, board="example", leads=path)
        with patch("sovereign.workers.build_opener") as opener:
            request = opener.return_value.open
            reply = request.return_value.__enter__.return_value
            reply.status = 200
            job = {
                "id": 123,
                "title": "Data Engineer",
                "absolute_url": "https://example.org/123",
            }
            reply.read.return_value = json.dumps(
                {"jobs": [job, job, job | {"id": 456, "title": "Receptionist"}]}
            ).encode()
            self.assertIn("1 new finding", cycle(self.db, cfg))
            request.assert_called_once_with(
                "https://boards-api.greenhouse.io/v1/boards/example/jobs",
                timeout=cfg.timeout,
            )
            self.assertIn("0 new findings", cycle(self.db, cfg))
            self.assertIn(
                "https://example.org/123", next(queue(self.db))["source_evidence"]
            )

    def test_removed_lead_cannot_be_approved_from_stale_tab(self):
        path = self.cfg.home / "leads.json"
        path.write_bytes(self.cfg.leads.read_bytes())
        cfg = replace(self.cfg, leads=path)
        cycle(self.db, cfg)
        old_id = self.ids("stage")[0]
        path.write_text("[]")
        self.assertNotIn("What To Do Next", cycle(self.db, cfg))
        self.assertEqual(list(queue(self.db)), [])
        self.assertEqual(status(self.db)["pending"], 0)
        with self.assertRaisesRegex(ValueError, "inactive"):
            decide(self.db, cfg, [old_id], True)
        path.write_bytes(self.cfg.leads.read_bytes())
        self.assertIn("0 new findings", cycle(self.db, cfg))
        self.assertIn(old_id, self.ids("stage"))


class WebClient(Workspace):
    def request(self, path="/", body=None, **headers):
        conn = http.client.HTTPConnection(self.host, timeout=5)
        try:
            if body is not None:
                headers.setdefault("Origin", "http://" + self.host)
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            conn.request("GET" if body is None else "POST", path, body, headers)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def get_json(self, path):
        code, body = self.request(path)
        self.assertEqual(code, 200, body[:150])
        return json.loads(body)

    def post(self, path, **data):
        token = re.search('name="token" content="([^"]+)"', self.request()[1])[1]
        return self.request(path, urlencode({"token": token, **data}))


class Dashboard(WebClient):
    def setUp(self):
        super().setUp()
        path = self.cfg.home / "local.json"
        item = json.loads(self.cfg.leads.read_text())[0]
        item["title"] = "Data <script>alert(1)</script>"
        path.write_text(json.dumps([item]))
        self.cfg = replace(self.cfg, leads=path)
        cycle(self.db, self.cfg)
        self.host = self.enterContext(serving(server(self.cfg, 0)))

    def test_settings_validate_and_hide_secrets(self):
        path = self.cfg.home / ".env"
        path.write_text("SO_PORT=8765\nOPENAI_API_KEY=fixture-private-value\n")
        with patch.dict(os.environ, OPENAI_API_KEY="fixture-private-value"):
            self.assertTrue(
                self.get_json("/api/settings")["credentials"]["OPENAI_API_KEY"]
            )
            for view in ("/api/state", "/api/settings", "/api/models", "/settings"):
                self.assertNotIn("fixture-private-value", self.request(view)[1])
        self.assertEqual(self.post("/api/environment", SO_PORT="9012")[0], 200)
        self.assertIn("SO_PORT=9012", path.read_text())
        self.assertEqual(self.get_json("/api/settings")["port"], 9012)
        self.assertIn("OPENAI_API_KEY=fixture-private-value", path.read_text())
        self.assertEqual(self.post("/api/environment", SO_HOME="/other")[0], 400)
        self.assertEqual(self.post("/api/settings", interval=0)[0], 400)
        self.assertEqual(self.post("/api/settings", home="other")[0], 400)
        self.assertEqual(
            self.post("/api/settings", interval=120, max_cycles_per_day=1)[0], 200
        )
        self.assertEqual(self.get_json("/api/state")["interval"], 120)
        self.assertEqual(self.post("/api/run")[0], 409)

    def test_memory_artifacts_sessions_and_board(self):
        data = self.get_json("/api/memory")[0]
        self.assertIn("note", data)
        base = "/api/artifacts/" + data["key"] + "/"
        self.assertIn("def audit", self.get_json(base + "csv_audit.py")["content"])
        self.assertEqual(
            json.loads(self.get_json(base + "results.json")["content"])["tests"], 2
        )
        for invalid in [
            base + ".env",
            base + "../operator.sqlite3",
            "/api/artifacts/../results.json",
            "/.env",
            "/app.js/../config.toml",
        ]:
            self.assertEqual(self.request(invalid)[0], 404)
        self.assertEqual(self.get_json("/api/tasks")[0]["state"], "awaiting_approval")
        for a in self.get_json("/api/approvals"):
            self.assertEqual(
                self.post("/decide", decision="approve", id=a["action_id"])[0], 303
            )
        self.assertEqual(self.get_json("/api/tasks")[0]["state"], "completed")
        trace = self.get_json("/api/sessions/1")
        self.assertEqual(sum(r["agent"] == "Operator" for r in trace), 3)
        self.assertEqual(sum(r.get("outcome") == "skipped" for r in trace), 5)
        self.assertTrue(all(r["run"] == 1 for r in trace))

    def test_old_findings_and_crashed_worker_still_render(self):
        self.db.execute("DELETE FROM tasks")
        self.db.execute(
            "INSERT INTO runs (started,ended,status) VALUES(1,2,'interrupted')"
        )
        self.assertEqual(self.get_json("/api/tasks")[0]["state"], "awaiting_approval")
        self.assertTrue(
            any(
                "interrupted" in row["message"]
                for row in self.get_json("/api/state")["activity"]
            )
        )

    def test_run_control_is_async_and_exclusive(self):
        started = threading.Event()
        release = threading.Event()

        def hold(*args):
            started.set()
            release.wait(5)
            return set(), []

        with patch("sovereign.supervisor.hunt", side_effect=hold):
            try:
                code, body = self.post("/api/run")
                self.assertEqual(code, 202)
                self.assertTrue(started.wait(3))
                self.assertEqual(json.loads(body)["run_id"], 2)
                self.assertEqual(
                    self.get_json("/api/state")["runs"][0]["status"], "running"
                )
                self.assertEqual(self.post("/api/run")[0], 409)
            finally:
                release.set()
        for _ in range(100):
            if self.one("SELECT status FROM runs WHERE id=2") != "running":
                break
            time.sleep(0.02)
        self.assertEqual(self.one("SELECT status FROM runs WHERE id=2"), "ok")

    def test_web_model_controls(self):
        code, page = self.request("/models/new")
        self.assertEqual(code, 200)
        token = re.search('name="token" content="([^"]+)"', page)[1]
        spec = dict(
            token=token,
            id="browser",
            provider="ollama",
            model_name="<script>X</script>",
            priority=10,
            capability_tier="fast",
            strengths="drafting,classification",
            daily_token_limit=2500,
            rpm_limit=4,
        )
        self.assertEqual(
            self.request("/models/add", urlencode(spec | {"token": "wrong"}))[0], 403
        )
        self.assertEqual(
            self.request("/models/add", urlencode(spec | {"api_key_env": "HOME"}))[0],
            400,
        )
        self.assertEqual(self.request("/models/add", urlencode(spec))[0], 303)
        model = self.get_json("/api/models")["models"][0]
        self.assertEqual(model["remaining"], 2500)
        self.assertEqual(model["status"], "disabled")
        self.assertNotIn("<script>", self.request("/models")[1])
        self.assertTrue(self.get_json("/api/models")["events"])
        self.assertEqual(
            self.request(
                "/models/toggle",
                urlencode(dict(token=token, id="browser", enabled="yes")),
            )[0],
            303,
        )
        self.assertTrue(self.get_json("/api/models")["models"][0]["enabled"])
        self.assertEqual(self.one("SELECT enabled FROM models WHERE id='browser'"), 1)

    def test_browser_review_and_guards(self):
        code, page = self.request()
        self.assertEqual(code, 200)
        state = self.get_json("/api/state")
        self.assertIn("What To Do Next", state["brief"]["body"])
        self.assertIn("<script>", state["priorities"][0]["title"])
        self.assertNotIn("<script>", page)
        self.assertIn('src="/app.js"', page)
        self.assertEqual(self.request(Host="other.local")[0], 403)
        token = re.search('name="token" content="([^"]+)"', page)[1]
        form = dict(token=token, id=self.ids("stage")[0], decision="approve")
        body = urlencode(form)
        self.assertEqual(
            self.request("/decide", body, Origin="https://other.invalid")[0], 403
        )
        self.assertEqual(
            self.request("/decide", urlencode(form | {"token": "wrong"}))[0], 403
        )
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 0)
        self.assertEqual(self.request("/decide", body)[0], 303)
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 1)
        self.assertEqual(self.request("/decide", body)[0], 400)
        reject = urlencode(
            form | {"id": self.ids("shortlist")[0], "decision": "reject"}
        )
        self.assertEqual(self.request("/decide", reject)[0], 303)
        self.assertIn("rejected", [r["state"] for r in self.get_json("/api/approvals")])
        self.assertIsNone(self.get_json("/api/state")["brief"])


class CLI(Workspace):
    def command(self, *args):
        return [sys.executable, "-m", "sovereign", "--home", str(self.cfg.home), *args]

    def run_cli(self, *args):
        return subprocess.check_output(
            self.command(*args), cwd=ROOT, timeout=15, encoding="utf-8"
        )

    def test_model_cli(self):
        self.run_cli(
            "add-model",
            "custom",
            "--provider",
            "openai_compatible",
            "--base-url",
            "http://127.0.0.1:1234/v1",
            "--model-name",
            "abc",
            "--tier",
            "frontier",
            "--strengths",
            "research,coding",
        )
        self.assertEqual(json.loads(self.run_cli("models"))[0]["status"], "disabled")
        self.run_cli("toggle-model", "custom", "--enabled")
        self.assertTrue(json.loads(self.run_cli("list-models"))[0]["enabled"])
        preview = json.loads(
            self.run_cli("test-routing", "--task", "coding", "--depth", "5")
        )
        self.assertEqual(preview["complexity"], "high")
        self.assertEqual(preview["chosen_model"], "custom")
        self.assertEqual(json.loads(self.run_cli("routes")), [])
        self.run_cli("toggle-model", "custom")
        self.assertFalse(json.loads(self.run_cli("models"))[0]["enabled"])

    def test_cli_end_to_end(self):
        self.assertIn("9 new pending", self.run_cli("run-once"))
        actions = json.loads(self.run_cli("queue"))
        self.assertIn("approved", self.run_cli("approve", actions[0]["action_id"]))
        self.assertIn("rejected", self.run_cli("reject", actions[1]["action_id"]))
        self.assertIn("Shortlisted", self.run_cli("brief"))
        self.assertEqual(json.loads(self.run_cli("status"))["pending"], 7)
        self.assertIn("0 new findings", self.run_cli("run-once"))

    def test_bounded_daemon_shutdown(self):
        if os.name == "nt":
            self.skipTest("POSIX signal test")
        for sig in (signal.SIGINT, signal.SIGTERM):
            self.db.execute("UPDATE scheduler SET next_run=0, daemon_state='starting'")
            initial = status(self.db)["usage"]["cycles"]
            proc = subprocess.Popen(self.command("daemon"), cwd=ROOT)
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    snapshot = status(self.db)
                    if (
                        snapshot["usage"]["cycles"] > initial
                        and snapshot["recent"][0]["status"] == "ok"
                    ):
                        break
                    time.sleep(0.05)
                else:
                    self.fail("No completed daemon cycle")
                proc.send_signal(sig)
                self.assertEqual(proc.wait(timeout=5), 0)
                self.assertEqual(status(self.db)["daemon_state"], "stopped")
                self.assertEqual(status(self.db)["pending"], 9)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
