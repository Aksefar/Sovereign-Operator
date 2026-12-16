"""Fresh workspaces, task intake, model controls and secret boundaries."""

import json
import os
import subprocess
import sys
from contextlib import closing
from unittest.mock import patch

from sovereign.briefing import brief
from sovereign.config import load_environment
from sovereign.inputs import has_sources
from sovereign.model_ui import cli_status
from sovereign.providers import check_model
from sovereign.registry import add, sync
from sovereign.router import events, infer, roster
from sovereign.store import connect, status
from sovereign.supervisor import cycle
from sovereign.web import server
from tests.http_fixtures import endpoints, model
from tests.test_interfaces import WebClient, serving
from tests.test_operator import ROOT


class Fresh(WebClient):
    populated = False

    def setUp(self):
        super().setUp()
        self.cfg.models_file.write_bytes((ROOT / "models.example.yaml").read_bytes())
        sync(self.db, self.cfg)
        self.host = self.enterContext(serving(server(self.cfg, 0)))

    def test_empty_install_even_after_brief_and_manual_cycle(self):
        self.assertFalse(has_sources(self.db, self.cfg))
        self.assertEqual(self.cfg.goals, [])
        self.assertEqual(json.loads(self.cfg.leads.read_text()), [])
        state = self.get_json("/api/state")
        for field in ("runs", "priorities", "models", "activity"):
            self.assertEqual(state[field], [])
        self.assertEqual(state["status"]["usage"]["tokens"], 0)
        self.assertEqual(brief(self.db, self.cfg), "")
        with patch("socket.create_connection", side_effect=AssertionError):
            self.assertEqual(
                cycle(self.db, self.cfg).strip(),
                "0 new findings, 0 new pending actions",
            )
        for endpoint in ("tasks", "memory", "approvals"):
            self.assertEqual(self.get_json("/api/" + endpoint), [])
        for table in (
            "brief",
            "inputs",
            "usage WHERE calls>0",
            "findings",
            "routes",
            "goals",
            "tasks",
            "actions",
            "models",
        ):
            self.assertEqual(self.one("SELECT count(*) FROM " + table), 0)
        state = self.get_json("/api/state")
        self.assertIsNone(state["brief"])
        self.assertEqual(state["priorities"], [])
        self.assertEqual(len(state["runs"]), 1)

    def test_task_uses_only_submitted_action_and_evidence_across_restart(self):
        task = dict(
            goal="user goal",
            title="unique request",
            evidence="user input",
            step="the exact instruction",
            kind="portfolio",
            action="external_write",
        )
        for invalid in [
            dict(action="infer"),
            dict(goal=" "),
            dict(minutes="nan"),
            dict(payoff="3"),
            dict(actions="stage"),
        ]:
            self.assertEqual(self.post("/api/tasks", **(task | invalid))[0], 400)
        for _ in range(2):
            self.assertEqual(self.post("/api/tasks", **task)[0], 200)
        self.assertEqual([x["state"] for x in self.get_json("/api/tasks")], ["queued"])
        self.assertEqual(self.get_json("/api/approvals"), [])
        with closing(connect(self.cfg)) as db:
            report = cycle(db, self.cfg)
        self.assertIn("1 new finding, 1 new pending action", report)
        self.assertFalse(has_sources(self.db, self.cfg))
        self.assertIn(task["step"], report)
        self.assertNotIn("weighted", report)
        state = self.get_json("/api/state")
        (directive,) = state["priorities"]
        self.assertIsNone(directive["score"])
        self.assertNotIn("minutes", directive)
        self.assertEqual(directive["goal"], task["goal"])
        self.assertEqual(self.get_json("/api/memory")[0]["draft"], task["step"])
        (item,) = self.get_json("/api/approvals")
        self.assertEqual(item["source_evidence"], task["evidence"])
        self.assertEqual(item["tier"], "HUMAN_ONLY")
        self.assertEqual(
            self.post("/decide", id=item["action_id"], decision="approve")[0], 303
        )
        self.assertIn("Manual handoff", self.get_json("/api/approvals")[0]["outcome"])
        self.assertEqual(self.get_json("/api/tasks")[0]["state"], "completed")
        self.assertIsNone(self.get_json("/api/state")["brief"])
        self.assertIn("0 new findings", cycle(self.db, self.cfg))

    def test_model_key_lifecycle_probe_limits_and_usage(self):
        with endpoints() as (base, records):
            key = "private-test-credential"
            fields = dict(provider="openai_compatible", base_url=base, api_key=key)
            code, body = self.post("/models/catalog", **fields)
            self.assertEqual((code, json.loads(body)), (200, {"names": ["custom"]}))
            self.assertFalse((self.cfg.home / ".env").exists())
            spec = dict(
                **fields,
                id="local-api",
                model_name="custom",
                provider_label="Private server",
                daily_token_limit=10000,
                rpm_limit=4,
                priority=1,
            )
            self.assertEqual(self.post("/models/add", **spec)[0], 303)
            (registered,) = self.get_json("/api/models")["models"]
            self.assertFalse(registered["enabled"])
            self.assertEqual(registered["provider_label"], spec["provider_label"])
            name = registered["api_key_env"]
            del os.environ[name]
            del os.environ[name + "_BASE_URL"]
            load_environment()
            self.assertTrue(
                json.loads(self.post("/models/test", id=spec["id"])[1])["available"]
            )
            self.assertEqual(records[-1][-1]["Authorization"], "Bearer " + key)
            self.assertEqual(status(self.db)["usage"]["calls"], 0)
            self.assertEqual(events(self.db), [])
            self.assertEqual(
                self.post("/models/toggle", id=spec["id"], enabled="yes")[0], 303
            )
            for cap, code in ((-1, 400), (0, 303), (9000, 303)):
                self.assertEqual(
                    self.post(
                        "/models/limits",
                        id=spec["id"],
                        daily_token_limit=cap,
                        rpm_limit=6,
                    )[0],
                    code,
                )
                if cap == 0:
                    self.assertEqual(roster(self.db)[0]["status"], "exhausted")
            with closing(connect(self.cfg)) as db:
                self.assertTrue(infer(self.cfg, db, "research", "test", {}, depth=4))
                result = roster(db)[0]
                self.assertEqual((result["remaining"], result["rpm_limit"]), (8975, 6))
            for path in ("/api/state", "/api/models", "/api/settings", "/models"):
                self.assertNotIn(key, self.request(path)[1])
            self.assertNotIn(key, "".join(self.db.iterdump()))
            self.assertEqual(
                self.post(
                    "/models/catalog",
                    provider="openai_compatible",
                    base_url=base + "/different",
                    api_key_env=name,
                )[0],
                400,
            )
            self.assertEqual(len(records), 3)

    def test_cli_probe_and_edit(self):
        with endpoints() as (base, records):
            add(self.db, model(base, "local", provider="ollama"))
            add(self.db, model(base, "unknown", provider="anthropic"))
            self.assertFalse(check_model(self.db, self.cfg, "unknown"))
            self.assertIn("anthropic-version", records[-1][-1])
            cli = [sys.executable, "-m", "sovereign", "--home", str(self.cfg.home)]
            for args in (
                [
                    "edit-limits",
                    "local",
                    "--daily-token-limit",
                    "2468",
                    "--rpm-limit",
                    "6",
                ],
                ["test-model", "local"],
            ):
                subprocess.run(cli + args, check=True, capture_output=True, timeout=10)
            self.assertEqual(roster(self.db)[0]["remaining"], 2468)
            self.assertEqual(records[-1][0], "/api/tags")
            self.assertEqual(events(self.db), [])
        self.assertEqual(self.post("/models/test", id="local")[0], 400)

    def test_no_usage_reporting_does_not_fabricate_counts(self):
        add(self.db, model("http://localhost:9000", "custom"))
        with patch("sovereign.router.complete", return_value=("result", None)):
            infer(self.cfg, self.db, "drafting", "test", {}, depth=1)
        (route,) = events(self.db)
        self.assertIsNone(route["tokens_used"])
        self.assertIsNone(roster(self.db)[0]["prompt_tokens"])
        self.assertGreater(route["budget_debit"], 0)
        self.assertEqual(status(self.db)["usage"]["tokens"], 0)

    def test_cli_login_status_is_categorical(self):
        with patch("shutil.which", return_value=None):
            self.assertIn("unavailable", cli_status())
        with (
            patch("shutil.which", return_value="/bin/codex"),
            patch("subprocess.run") as run,
        ):
            run.return_value = subprocess.CompletedProcess(
                [], 0, b"Logged in using ChatGPT", b"secret"
            )
            self.assertEqual(cli_status(), "Codex signed in with ChatGPT")
            self.assertEqual(run.call_args.args[0], ["/bin/codex", "login", "status"])
