import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from sovereign.config import load
from sovereign.policy import POLICY, Tier, decide, queue
from sovereign.store import connect, status
from sovereign.supervisor import Paused, claim, cycle
from sovereign.workers import hunt, validate
from tests.fixtures import inputs

ROOT = Path(__file__).resolve().parents[1]


class Workspace(unittest.TestCase):
    populated = True

    def setUp(self):
        env = patch.dict(
            os.environ,
            {k: v for k, v in os.environ.items() if not k.startswith("SO_")},
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["SO_ENV_FILE"] = str(Path(tmp.name) / ".env")
        os.environ["SO_MODELS"] = str(Path(tmp.name) / "models.yaml")
        if self.populated:
            os.environ["SO_CONFIG"] = inputs(ROOT, tmp.name)
        self.cfg = load(home=tmp.name)
        self.db = connect(self.cfg)
        self.addCleanup(self.db.close)

    def one(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def ids(self, tool):
        return [a["action_id"] for a in queue(self.db) if a["tool"] == tool]


class Recovery(Workspace):
    def test_dry_cycle_replay_after_restart(self):
        with patch(
            "socket.create_connection", side_effect=AssertionError("network in dry run")
        ):
            result = cycle(self.db, self.cfg)
        self.assertIn("3 new findings, 9 new pending actions", result)
        self.assertIn("What To Do Next", result)
        self.assertLess(result.index("60.0 weighted"), result.index("44.0 weighted"))
        self.assertIn("24.0 weighted", result)
        self.assertEqual(self.one("SELECT count(*) FROM goals WHERE active"), 2)
        self.assertEqual(status(self.db)["usage"]["calls"], 0)
        for row in self.db.execute("SELECT proof FROM findings"):
            folder = self.cfg.home / row[0]
            self.assertTrue(list(folder.glob("*.py")))
            evidence = json.loads((folder / "results.json").read_text())
            self.assertEqual(evidence["tests"], 2)
            self.assertGreater(evidence["seconds"], 0)
        action = self.ids("stage")[0]
        decide(self.db, self.cfg, [action], True)
        self.db.close()
        with closing(connect(self.cfg)) as restored:
            self.assertIn("0 new findings", cycle(restored, self.cfg))
            self.assertEqual(len(list(queue(restored, True))), 9)
            self.assertEqual(status(restored)["pending"], 8)
            self.assertEqual(
                restored.execute("SELECT count(*) FROM staged").fetchone()[0], 1
            )
            self.assertEqual(status(restored)["usage"]["cycles"], 2)

    def test_stale_lease_recovery_and_live_exclusion(self):
        claim(self.db, self.cfg, False)
        with closing(connect(self.cfg)) as other:
            with self.assertRaises(Paused):
                cycle(other, self.cfg)
            self.db.execute("UPDATE scheduler SET heartbeat=0")
            cycle(other, self.cfg)
        self.assertEqual(self.one("SELECT status FROM runs WHERE id=1"), "interrupted")
        self.assertEqual(self.one("SELECT status FROM runs WHERE id=2"), "ok")

    def test_exponential_backoff_recovers(self):
        broken = replace(self.cfg, leads=self.cfg.home / "missing.json")
        for wait in (5, 10, 20):
            now = time.time()
            with self.assertRaises(FileNotFoundError):
                cycle(self.db, broken)
            self.assertAlmostEqual(status(self.db)["next_run"] - now, wait, delta=1)
            with self.assertRaises(Paused):
                cycle(self.db, self.cfg)
            self.db.execute("UPDATE scheduler SET next_run=0")
        cycle(self.db, self.cfg)
        self.assertEqual(status(self.db)["failures"], 0)
        with self.assertRaises(Paused):
            cycle(self.db, self.cfg, scheduled=True)

    def test_caps_and_inactive_goals(self):
        cfg = replace(self.cfg, max_new_per_cycle=1, max_cycles_per_day=2)
        self.assertIn("1 new finding", cycle(self.db, cfg))
        no_portfolio = replace(cfg, goals=cfg.goals[:1])
        self.assertNotIn("text frequency", cycle(self.db, no_portfolio))
        with self.assertRaisesRegex(Paused, "Daily"):
            cycle(self.db, cfg)
        self.assertEqual(status(self.db)["usage"]["cycles"], 2)

    def test_failure_after_proof_before_queue_is_recoverable(self):
        with patch("sovereign.supervisor.enqueue", side_effect=ValueError("injected")):
            with self.assertRaises(ValueError):
                cycle(self.db, self.cfg)
        self.assertEqual(self.one("SELECT count(*) FROM findings"), 0)
        self.assertEqual(status(self.db)["pending"], 0)
        self.db.execute("UPDATE scheduler SET next_run=0")
        cycle(self.db, self.cfg)
        self.assertEqual(status(self.db)["pending"], 9)
        self.assertEqual(len(list((self.cfg.home / "proof").iterdir())), 3)

    def test_kanban_transitions_and_error(self):
        from sovereign.cockpit import board

        def fail(*args):
            states = [t["state"] for t in board(self.db)]
            self.assertEqual(states.count("queued"), 2)
            self.assertEqual(states.count("running"), 1)
            raise RuntimeError("interrupted build")

        with (
            patch("sovereign.supervisor.build", side_effect=fail),
            self.assertRaises(RuntimeError),
        ):
            cycle(self.db, self.cfg)
        self.assertEqual([r["state"] for r in board(self.db)], ["failed"] * 3)

    def test_input_validation(self):
        lead = hunt(self.cfg, self.db)[1][0][2]
        for bad in (
            dict(minutes=0),
            dict(chance=1.5),
            dict(project="../../foo"),
            dict(payoff=True),
        ):
            with self.assertRaises(ValueError):
                validate(lead | bad)
        for endpoint in (
            "https://example.org:8080",
            "http://127.0.0.1:8000@elsewhere:80",
            "http://127.0.0.1:9/path",
        ):
            with (
                patch.dict(os.environ, SO_ENDPOINT=endpoint),
                self.assertRaises(ValueError),
            ):
                load(ROOT / "config.toml")


class Approval(Workspace):
    def setUp(self):
        super().setUp()
        cycle(self.db, self.cfg)

    def test_queue_and_private_actions_blocked_until_approved(self):
        required = {
            "action_id",
            "proposed_action",
            "rationale",
            "source_evidence",
            "risk_level",
            "reversible",
            "recommended_decision",
        }
        for row in queue(self.db):
            self.assertTrue(required <= row.keys())
            self.assertIsInstance(row["reversible"], bool)
            self.assertEqual(row["state"], "pending")
        self.assertEqual(self.one("SELECT count(*) FROM shortlist"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 0)
        batch = self.ids("shortlist")
        single = self.ids("stage")[0]
        with self.assertRaises(ValueError):
            decide(self.db, self.cfg, [batch[0], single], True)
        self.assertEqual(self.one("SELECT count(*) FROM shortlist"), 0)
        decide(self.db, self.cfg, batch, True)
        self.assertEqual(self.one("SELECT count(*) FROM shortlist"), 3)
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 0)
        decide(self.db, self.cfg, [single], True)
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 1)
        self.assertEqual(
            self.one(
                "SELECT count(*) FROM staged s JOIN findings f ON s.finding=f.key WHERE s.body=f.draft"
            ),
            1,
        )
        with self.assertRaises(ValueError):
            decide(self.db, self.cfg, [single], True)

    def test_rejection_persists(self):
        aid = self.ids("shortlist")[0]
        decide(self.db, self.cfg, [aid], False)
        self.assertNotIn("text frequency", cycle(self.db, self.cfg))
        with self.assertRaises(ValueError):
            decide(self.db, self.cfg, [aid], True)

    def test_human_approval_is_non_executable(self):
        for tool in (
            "message",
            "publish",
            "spend",
            "order",
            "production",
            "account",
            "external_write",
        ):
            self.assertEqual(POLICY[tool], Tier.HUMAN)
        with (
            patch("socket.create_connection", side_effect=AssertionError),
            patch("subprocess.run", side_effect=AssertionError),
        ):
            for aid in self.ids("message") + self.ids("publish"):
                self.assertIn(
                    "Manual handoff only", decide(self.db, self.cfg, [aid], True)[0]
                )
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM shortlist"), 0)

    def test_policy_mismatch_fails_closed(self):
        aid = self.ids("message")[0]
        self.db.execute(
            "UPDATE actions SET tier='BATCH_APPROVAL' WHERE action_id=?", (aid,)
        )
        with self.assertRaises(PermissionError):
            decide(self.db, self.cfg, [aid], True)
        with patch.dict(POLICY, hunt=Tier.HUMAN), self.assertRaises(PermissionError):
            hunt(self.cfg, self.db)

    def test_concurrent_reviews_only_commit_once(self):
        aid = self.ids("stage")[0]

        def approve(_):
            with closing(connect(self.cfg, False)) as db:
                try:
                    decide(db, self.cfg, [aid], True)
                    return True
                except ValueError:
                    return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(approve, range(2))), 1)
        self.assertEqual(self.one("SELECT count(*) FROM staged"), 1)
