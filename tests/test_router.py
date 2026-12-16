import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from sovereign.registry import add, normalize, sync, toggle
from sovereign.router import classify, events, infer, preview, reserve, roster, settle
from sovereign.store import connect, usage
from sovereign.supervisor import claim, cycle
from tests.http_fixtures import drill, endpoints, model
from tests.test_operator import ROOT, Workspace


class Scenarios(TestCase):
    def test_task_classifier(self):
        self.assertEqual(classify("drafting"), "low")
        self.assertEqual(classify("research", 1500), "medium")
        self.assertEqual(classify("coding", 4096), "high")
        self.assertEqual(classify("reasoning", depth=4), "high")
        self.assertEqual(classify("classification", depth=2, retries=2), "high")

    def test_real_cli_cap_then_429_then_secondary(self):
        report = drill()
        self.assertIn("What To Do Next", report["brief"])
        self.assertEqual(report["pending"], 9)
        self.assertEqual(
            report["calls"][:6],
            ["local", "capped", "local", "local", "limited", "secondary"],
        )
        self.assertEqual(report["calls"].count("limited"), 1)
        self.assertEqual(report["calls"].count("capped"), 1)
        decisions = report["routes"]
        self.assertEqual(
            [r["complexity"] for r in decisions[:3]], ["low", "high", "medium"]
        )
        self.assertEqual(
            decisions[5]["fallback_chain_used"],
            ["capped (exhausted)", "limited (HTTP 429)"],
        )
        self.assertEqual(decisions[5]["tokens_used"], 25)
        models = {m["id"]: m for m in report["models"]}
        self.assertEqual(models["capped"]["status"], "exhausted")
        self.assertEqual(models["capped"]["remaining"], 0)
        self.assertEqual(models["limited"]["status"], "cooling_down")
        self.assertGreater(
            models["limited"]["cooldown_until"], decisions[4]["created"] + 90
        )
        self.assertEqual(models["secondary"]["prompt_tokens"], 100)
        self.assertEqual(models["secondary"]["completion_tokens"], 25)

    def test_single_model_all_workers_all_levels(self):
        report = drill(single=True)
        self.assertEqual(report["calls"], ["local"] * 15)
        self.assertEqual({r["outcome"] for r in report["routes"]}, {"ok"})
        self.assertEqual(
            {r["complexity"] for r in report["routes"]}, {"low", "medium", "high"}
        )
        self.assertEqual(report["pending"], 9)

    def test_unsafe_definitions_refused(self):
        base = model("https://example.org/v1", "test")
        for change in (
            {"base_url": "http://example.org"},
            {"base_url": "https://user:secret@example.org"},
            {"base_url": "https://example.org?token=a"},
            {"api_key": "secret"},
            {"api_key_env": "OPENAI_API_KEY"},
            {"daily_token_limit": -1},
            {"rpm_limit": True},
            {"enabled": "true"},
            {"strengths": ["invalid"]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(base | change)


class Routing(Workspace):
    def setUp(self):
        super().setUp()
        self.url, self.records = self.enterContext(endpoints())

    def ask(self, task="reasoning", depth=4):
        return infer(self.cfg, self.db, task, "Give a short answer.", {}, depth=depth)

    def test_selection_strength_and_priority(self):
        for spec in (
            model(self.url, "general", priority=100),
            model(self.url, "fit", strengths=["coding"]),
            model(self.url, "fit2", strengths=["coding"], priority=1),
            model(self.url, "small", "fast"),
            model(self.url, "middle", "balanced"),
        ):
            add(self.db, spec)
        self.assertIn("fit2", self.ask("coding"))
        self.assertIn("middle", self.ask("coding", 2))
        self.assertIn("small", self.ask("drafting", 1))
        self.assertIn("general", self.ask("research"))
        self.assertEqual(len(events(self.db)), 4)

    def test_dynamic_custom_and_durable_toggle(self):
        sync(self.db, self.cfg)
        self.assertIsNone(self.ask())
        with closing(connect(self.cfg)) as other:
            add(
                other,
                model(
                    self.url + "/custom/v1",
                    "mine",
                    "fast",
                    "openai_compatible",
                    api_key_env="TEST_ROUTE_KEY",
                ),
            )
        self.assertIsNone(self.ask())
        self.assertEqual(roster(self.db)[0]["status"], "missing_key")
        with patch.dict(os.environ, TEST_ROUTE_KEY="fixture-value"):
            self.assertIn("mine", self.ask())
            path, _, payload, headers = self.records[0]
            self.assertEqual(path, "/custom/v1/chat/completions")
            self.assertEqual(headers["Authorization"], "Bearer fixture-value")
            self.assertEqual(payload["max_tokens"], self.cfg.output_tokens)
            self.assertNotIn("fixture-value", repr(roster(self.db) + events(self.db)))
            toggle(self.db, "mine", False)
            with closing(connect(self.cfg)) as reopened:
                sync(reopened, self.cfg)
                self.assertEqual(roster(reopened)[0]["status"], "disabled")
                self.assertEqual(roster(reopened)[0]["tokens_used"], 25)

    def test_anthropic_auth_and_usage(self):
        add(
            self.db,
            model(self.url, "claude", provider="anthropic", api_key_env="TEST_CLAUDE"),
        )
        with patch.dict(os.environ, TEST_CLAUDE="fixture-value"):
            self.assertIn("claude", self.ask())
        path, _, body, headers = self.records[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["x-api-key"], "fixture-value")
        self.assertIn("anthropic-version", headers)
        self.assertEqual(body["max_tokens"], 256)
        self.assertEqual(usage(self.db, time.time())["tokens"], 25)

    def test_official_https_adapters_and_global_quota(self):
        add(self.db, model("", "primary", priority=10))
        add(self.db, model("", "secondary", provider="anthropic"))
        with (
            patch.dict(
                os.environ,
                OPENAI_API_KEY="synthetic-openai",
                ANTHROPIC_API_KEY="synthetic-claude",
            ),
            patch("sovereign.providers.build_opener") as opener,
        ):
            reply = opener.return_value.open.return_value.__enter__.return_value
            reply.getcode.return_value = 200
            reply.read.return_value = json.dumps(
                dict(
                    content=[dict(type="text", text="model result")],
                    usage=dict(input_tokens=42, output_tokens=11),
                )
            ).encode()
            request = opener.return_value.open
            request.side_effect = [
                HTTPError(
                    "https://api.openai.com/v1/chat/completions",
                    429,
                    "quota",
                    {},
                    BytesIO(b"insufficient_quota"),
                ),
                request.return_value,
            ]
            self.assertEqual(self.ask(), "model result")
            first, second = [call.args[0] for call in request.call_args_list]
            self.assertEqual(
                first.full_url, "https://api.openai.com/v1/chat/completions"
            )
            self.assertEqual(
                first.get_header("Authorization"), "Bearer synthetic-openai"
            )
            self.assertEqual(json.loads(first.data)["max_completion_tokens"], 256)
            self.assertEqual(second.full_url, "https://api.anthropic.com/v1/messages")
            self.assertEqual(second.get_header("X-api-key"), "synthetic-claude")
            self.assertIsNone(second.get_header("Authorization"))
            self.assertEqual(
                events(self.db)[0]["fallback_chain_used"], ["primary (quota)"]
            )
            self.assertNotIn("synthetic-", repr(events(self.db) + roster(self.db)))

    def test_stale_worker_keeps_charge_across_restart(self):
        add(self.db, model(self.url, "one"))
        run = claim(self.db, self.cfg, False)
        reserve(self.db, self.cfg, run, "coding", "high", 800, set(), [])
        self.db.execute("UPDATE scheduler SET heartbeat=0")
        with closing(connect(self.cfg)) as other:
            claim(other, self.cfg, False)
            self.assertEqual(events(other)[0]["outcome"], "interrupted")
            self.assertEqual(roster(other)[0]["budget_debit"], 800)
            self.assertIsNone(roster(other)[0]["tokens_used"])
            self.assertEqual(usage(other, time.time())["budget_debit"], 800)

    def test_quota_and_timeout_chain(self):
        add(self.db, model(self.url, "dead", priority=3))
        add(self.db, model(self.url, "quota", priority=2))
        add(self.db, model(self.url, "working", "fast", "ollama"))
        from sovereign.providers import complete

        def respond(m, *args):
            if m["id"] == "dead":
                raise TimeoutError
            return complete(m, *args)

        with patch("sovereign.router.complete", side_effect=respond):
            self.assertIn("working", self.ask())
            self.assertEqual(
                events(self.db)[0]["fallback_chain_used"],
                ["dead (TimeoutError)", "quota (quota)"],
            )
            self.assertIn("working", self.ask())
        with closing(connect(self.cfg)) as other:
            self.assertEqual(
                [m["status"] for m in roster(other)],
                ["cooling_down", "cooling_down", "ready"],
            )
            self.assertEqual(len(events(other)), 4)

    def test_budget_and_rpm_no_network_when_blocked(self):
        add(self.db, model(self.url, "tiny", daily_token_limit=3, priority=3))
        add(self.db, model(self.url, "metered", rpm_limit=1))
        self.assertIn("metered", self.ask())
        self.assertIsNone(self.ask())
        self.assertIn(
            "tiny (exhausted)",
            events(self.db)[0]["fallback_chain_used"],
        )
        self.assertEqual(len(self.records), 1)
        tomorrow = roster(self.db, time.time() + 86400)
        self.assertTrue(
            all(m["calls"] == 0 and m["tokens_used"] == 0 for m in tomorrow)
        )

    def test_parallel_reservations_cannot_overspend(self):
        add(self.db, model(self.url, "one", daily_token_limit=1000))

        def attempt(_):
            with closing(connect(self.cfg, False)) as other:
                return reserve(other, self.cfg, None, "coding", "high", 800, set(), [])

        with ThreadPoolExecutor(4) as pool:
            outcomes = list(pool.map(attempt, range(4)))
        claimed = [(m, rid) for m, rid in outcomes if m]
        self.assertEqual(len(claimed), 1)
        self.assertEqual(roster(self.db)[0]["remaining"], 200)
        m, rid = claimed[0]
        settle(self.db, m, rid, (80, 20), None)
        self.assertEqual(roster(self.db)[0]["remaining"], 900)
        with self.assertRaises(RuntimeError):
            settle(self.db, m, rid, (80, 20), None)

    def test_yaml_reload_and_cli_coexistence(self):
        path = self.cfg.models_file
        path.write_bytes((ROOT / "models.example.yaml").read_bytes())
        sync(self.db, self.cfg)
        self.assertEqual(roster(self.db), [])
        path.write_text(f"""models:
  - id: from-file
    provider: ollama
    base_url: {self.url}
    model_name: file
    enabled: true
    capability_tier: fast
""")
        cfg = replace(self.cfg, max_new_per_cycle=1)
        cycle(self.db, cfg)
        self.assertEqual(len(self.records), 5)
        toggle(self.db, "from-file", False)
        add(self.db, model(self.url, "custom"))
        cycle(self.db, cfg)
        self.assertEqual([r[1] for r in self.records[5:]], ["custom"] * 5)
        self.assertEqual(len(roster(self.db)), 2)
        path.write_text("models: []")
        sync(self.db, cfg)
        self.assertEqual([m["id"] for m in roster(self.db)], ["custom"])
        path.write_text("models: [")
        with self.assertRaises(ValueError):
            sync(self.db, cfg)
        self.assertEqual(roster(self.db)[0]["id"], "custom")

    def test_free_preview_does_not_consume_tokens(self):
        add(self.db, model(self.url, "single", "fast"))
        self.assertEqual(
            preview(self.db, self.cfg, "research", 300, 4, 0)["chosen_model"], "single"
        )
        self.assertEqual(self.records, [])
        self.assertEqual(events(self.db), [])
