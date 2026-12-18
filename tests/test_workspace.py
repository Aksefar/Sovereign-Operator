"""Cross-surface invariants in private, empty workspaces."""

import hashlib
import hmac
import json
import os
import threading
import time
from contextlib import closing
from unittest.mock import patch

from sovereign import approvals, gateway, kanban, memory, phone, skills
from sovereign.inputs import submit
from sovereign.operator import Operator, message
from sovereign.policy import decide, queue
from sovereign.preferences import DEFAULTS, configure, get
from sovereign.registry import add
from sovereign.router import infer
from sovereign.security import check_app
from sovereign.store import connect
from sovereign.supervisor import Paused, cycle
from sovereign.tools import ToolError, Tools
from sovereign.web import server
from tests.http_fixtures import endpoints, model
from tests.test_interfaces import WebClient, serving
from tests.test_operator import Workspace


class Board(WebClient):
    populated = False

    def setUp(self):
        super().setUp()
        self.httpd = server(self.cfg, 0)
        self.host = self.enterContext(serving(self.httpd))

    def submit(self, path, **data):
        status, body = self.post("/operator/" + path, **data)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def state(self):
        return self.get_json("/operator/state")

    def wait(self, predicate):
        for _ in range(150):
            state = self.state()
            if predicate(state):
                return state
            time.sleep(0.02)
        self.fail("Timed out waiting for state")

    def test_create_move_edit_delete_and_stale_update(self):
        for k in ("cards", "skills", "approved", "threads", "messages"):
            self.assertEqual(self.state()[k], [])
        self.assertEqual(self.get_json("/operator/memory"), [])
        cid = self.submit(
            "card",
            action="create",
            title="Review",
            priority="urgent",
            tags="one, two, one",
        )["id"]
        (c,) = self.state()["cards"]
        self.assertEqual(c["tags"], ["one", "two"])
        self.assertEqual(c["state"], "backlog")
        self.submit(
            "card",
            action="edit",
            id=cid,
            title="Review and sign",
            tags="",
            state="queued",
        )
        with closing(connect(self.cfg)) as db:
            (restored,) = kanban.cards(db)
            self.assertEqual(restored["state"], "queued")
            self.assertEqual(restored["priority"], "urgent")
            self.assertEqual(restored["tags"], [])
        for data in (
            dict(updated=c["updated"]),
            dict(state="done"),
            dict(state="awaiting_approval"),
        ):
            self.assertEqual(
                self.post("/operator/card", id=cid, action="edit", **data)[0], 400
            )
        self.submit("card", action="delete", id=cid)
        self.assertFalse(self.state()["cards"])

    def test_promote_pending_then_approve_reject_and_pause(self):
        self.submit("preferences", execution="true")
        for action, expected in [
            ("approve", "done"),
            ("reject", "blocked"),
            ("pause", "blocked"),
        ]:
            self.submit(
                "chat",
                tool="write",
                arguments=json.dumps(dict(path=action, text="checked")),
            )
            live = self.wait(lambda s: s["pending"])
            goal = live["messages"][0]["id"]
            self.submit("card", action="goal", message=goal)
            self.submit("card", action="goal", message=goal)
            c = self.state()["cards"][0]
            self.assertEqual(
                (c["state"], c["trace"], c["session"]),
                ("awaiting_approval", goal, live["thread"]),
            )
            self.assertEqual(
                self.post("/operator/card", id=c["id"], action="delete")[0], 400
            )
            if action == "pause":
                gateway.command(self.db, "PAUSE")
            else:
                self.submit(
                    "decide", decision=action, id=live["pending"][0]["action_id"]
                )
            final = self.wait(lambda s: not s["busy"])
            c = final["cards"][0]
            self.assertEqual(c["state"], expected)
            self.assertEqual(
                (self.cfg.home / "workspace" / action).exists(), expected == "done"
            )
            if expected == "done":
                self.assertIn(hashlib.sha256(b"checked").hexdigest(), c["receipt"])
        self.assertEqual(len(final["cards"]), 3)
        self.assertTrue(final["paused"])

    def test_run_board_card_and_plain_text_is_not_verification(self):
        with endpoints() as (url, _):
            add(self.db, model(url, "one"))
            self.submit("card", action="create", title="Check files")
            (c,) = self.state()["cards"]
            self.submit("card", action="run", id=c["id"], updated=c["updated"])
            (c,) = self.wait(lambda s: not s["busy"])["cards"]
            self.assertEqual(c["state"], "backlog")
            self.assertIsNone(c["receipt"])
            self.assertTrue(c["trace"])

    def test_daemon_and_approved_brief(self):
        for action in ["stage", "shortlist"]:
            submit(
                self.db,
                goal="work",
                title=action,
                evidence="input",
                step="check",
                kind="portfolio",
                action=action,
            )
        self.assertEqual([c["state"] for c in kanban.cards(self.db)], ["queued"] * 2)
        cycle(self.db, self.cfg)
        self.assertEqual(
            [c["state"] for c in kanban.cards(self.db)], ["awaiting_approval"] * 2
        )
        for row in queue(self.db):
            ok = row["tool"] == "stage"
            aid = row["action_id"]
            self.assertEqual(
                self.post("/operator/card", action="brief", id=aid)[0], 400
            )
            decide(self.db, self.cfg, [aid], ok)
            if ok:
                self.submit("card", action="brief", id=aid)
        self.assertCountEqual(
            [c["state"] for c in self.state()["cards"]], ["backlog", "done", "blocked"]
        )

    def test_secret_boundaries_and_transcript(self):
        key = "unique-managed-credential"
        os.environ["OPENAI_API_KEY"] = key
        with endpoints() as (url, records):
            add(self.db, model(url, "local", "fast", "ollama"))
            root = self.cfg.home / "workspace"
            root.mkdir()
            (root / "evidence").write_text(
                f"Cookie: sid=opaque-cookie\nApi-Key: hidden-value\n{key}"
            )
            thread = self.submit(
                "chat", tool="read", arguments=json.dumps(dict(path="evidence"))
            )
            self.wait(lambda s: not s["busy"])
            self.submit(
                "chat", prompt="Authorization: Bearer private-token\n" + key, **thread
            )
            state = self.wait(lambda s: not s["busy"])
            infer(self.cfg, self.db, "drafting", "summarize", {"note": key}, depth=1)
            trace = self.get_json(f"/operator/trace/{thread['thread']}.json")
            md = self.request(f"/operator/trace/{thread['thread']}.md")[1]
            self.assertIn("verification", md)
            self.assertEqual(trace["timeline"][2]["result"], "passed")
            self.assertIn("[redacted]", str(records[0][2]))
            for value in (key, "hidden-value", "opaque-cookie", "private-token"):
                self.assertNotIn(
                    value,
                    str((trace, md, state, [r[2] for r in records]))
                    + "".join(self.db.iterdump()),
                )


class Workflows(Workspace):
    populated = False

    def setUp(self):
        super().setUp()
        self.op = Operator(self.cfg)
        self.addCleanup(self.op.close)

    def run_step(self, **kwargs):
        thread = self.op.start(self.db, "", **kwargs)
        self.op.worker.join(5)
        self.assertIsNone(self.op.thread)
        return thread

    def test_recovery_record_versions_replay_and_output_drift(self):
        args = ("read", dict(path="report"))
        session = self.run_step(call=args)
        with self.assertRaises(ToolError):
            skills.record(self.db, session, "Report")
        path = self.cfg.home / "workspace/report"
        path.write_text("version one")
        self.run_step(call=args, thread=session)
        sid = skills.record(self.db, session, "Report")
        second = skills.record(self.db, session, "Report")
        skills.fork(self.db, second, "New report")
        self.assertEqual(
            [(r["version"], r["parent"]) for r in skills.catalog(self.db)],
            [(1, second), (2, sid), (1, None)],
        )
        manifest = skills.detail(self.db, sid)
        self.assertIn("read failed", manifest["guards"][0])
        self.assertEqual(len(manifest["steps"]), 1)
        self.run_step(skill=sid)
        self.assertEqual(self.one("SELECT count(*) FROM routes"), 0)
        self.assertEqual(self.one("SELECT state FROM turns ORDER BY id DESC"), "done")
        path.write_text("version two")
        self.run_step(skill=second)
        self.assertEqual(
            self.one("SELECT state FROM turns ORDER BY id DESC"), "blocked"
        )

    def test_local_summary_budget_rate_limit_fallback_and_no_remote(self):
        session = self.run_step(call=("list", {}))
        sid = skills.record(self.db, session, "Inspect")
        with endpoints() as (url, records):
            add(self.db, model("https://example.org", "remote", "fast", priority=100))
            add(self.db, model(url, "spent", "fast", daily_token_limit=1, priority=90))
            add(self.db, model(url, "limited", "fast", priority=80))
            add(self.db, model(url, "last", "balanced"))
            self.run_step(skill=sid, summarize=True)
            self.assertEqual([r[1] for r in records], ["limited", "last"])
            self.assertIn(
                "spent",
                self.one("SELECT fallback_chain_used FROM routes ORDER BY id DESC"),
            )
            self.db.execute("UPDATE models SET enabled=0 WHERE id!='remote'")
            self.run_step(skill=sid, summarize=True)
            self.assertEqual(
                self.one("SELECT count(*) FROM routes WHERE chosen_model='remote'"), 0
            )

    def test_mcp_and_skill_scan(self):
        os.environ["SO_MCP_URLS"] = "https://example.org/mcp"
        skills.register_mcp(self.db, dict(name="safe", url=os.environ["SO_MCP_URLS"]))
        for spec in (
            dict(name="n", command="shell"),
            dict(name="n", url="http://example.org"),
            dict(name="n", url="https://elsewhere.org/mcp"),
        ):
            with self.assertRaises(ToolError):
                skills.register_mcp(self.db, spec)
        for tool, args in [
            ("read", dict(path="../.env")),
            ("write", dict(path="file", text="x")),
            ("shell", dict(command="pwd; rm", path="")),
            ("script", dict(code="1", input="")),
        ]:
            with self.assertRaises(ToolError):
                skills.save(
                    self.db,
                    dict(
                        name="bad",
                        guards=[],
                        steps=[dict(tool=tool, args=args, sha256="0" * 64)],
                    ),
                )
        self.assertFalse(skills.catalog(self.db))

    def test_host_injection_policy_and_sandbox(self):
        os.environ.update(
            SO_SERVICE_LEDGER_URL="https://example.org/read",
            SO_SERVICE_LEDGER_TOKEN="host-only-value",
        )
        configure(self.db, dict(services="true"))
        with patch("sovereign.security.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.status = 204
            self.op.start(self.db, "", call=("service.get", dict(alias="LEDGER")))
            for _ in range(100):
                pending = approvals.pending(self.db)
                if pending:
                    break
                time.sleep(0.02)
            self.assertFalse(opener.called)
            self.assertIn("https://example.org/read", pending[0]["risk"])
            approvals.decide(self.db, pending[0]["action_id"], "approve")
            self.op.worker.join(5)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.headers["Authorization"], "Bearer host-only-value")
            self.assertNotIn("host-only-value", "".join(self.db.iterdump()))
        tools = Tools(self.cfg.home, threading.Event())
        self.addCleanup(tools.close)
        settings = DEFAULTS | dict(browser=True, desktop=True, hosts="example.org")
        for name, args in [
            ("browser.navigate", dict(url="https://other.org")),
            ("desktop.hotkey", dict(keys="ctrl+alt+delete")),
            ("browser.fill", dict(selector="#password", text="hidden")),
        ]:
            with self.assertRaises(ToolError):
                tools.dispatch(name, args, settings, approved=True)
        with self.assertRaises(ToolError):
            tools.dispatch(
                "desktop.capture",
                {},
                settings | dict(backend="sandbox_workspace"),
                approved=True,
            )
        with patch("sovereign.security.foreground", return_value="Editor"):
            check_app({"editor"})
            with self.assertRaises(ToolError):
                check_app({"browser"})

    def test_memory_compaction_and_provenance(self):
        for i in range(210):
            memory.remember(self.db, "episodic_runs", str(i), "checked", f"trace:{i}")
        self.assertEqual(len(memory.entries(self.db)), 200)
        for body in ("first", "updated"):
            memory.remember(
                self.db, "entities_facts", "fact", body, "operator note", 0.9
            )
        latest = memory.entries(self.db)[0]
        self.assertEqual(latest["confidence"], 0.9)
        self.assertEqual(memory.context(self.db), "fact: updated")
        self.assertGreater(latest["timestamp"], 0)


class Gateway(Workspace):
    populated = False

    def test_server_joins_gateway_workers_before_returning(self):
        with server(self.cfg, 0) as httpd:
            self.assertEqual(len(httpd.listeners), len(phone.FIELDS) + 1)
            self.assertTrue(all(worker.is_alive() for worker in httpd.listeners))
        self.assertFalse(any(worker.is_alive() for worker in httpd.listeners))

    def test_parser_and_codes(self):
        for invalid in (
            "status now",
            "TASK",
            "PAUSE\nRESUME",
            "APPROVE wrong",
            "TASK x\nTASK y",
        ):
            self.assertIsNone(gateway.parse(invalid))
        self.assertEqual(gateway.parse("task Update notes"), ("task", "Update notes"))
        self.db.execute("INSERT INTO conversations VALUES(1,'session',0)")
        for action in ("APPROVE", "REJECT"):
            mid = message(self.db, 1, "tool", "Pending")
            _, code = approvals.request(self.db, mid, "risk")
            cmd = action + " " + code
            self.assertEqual(
                gateway.command(self.db, cmd),
                action.title() + ("d" if action == "APPROVE" else "ed"),
            )
            self.assertIn("expired", gateway.command(self.db, cmd))
        gateway.command(self.db, "PAUSE")
        with self.assertRaises(Paused):
            cycle(self.db, self.cfg)
        self.assertIn("Paused", gateway.command(self.db, "STATUS"))
        gateway.command(self.db, "RESUME")
        self.assertFalse(get(self.db, "paused"))

    def test_sms_and_email_polling_auth_and_deduplication(self):
        configure(self.db, dict(steering="true"))
        token = "a" * 20
        os.environ["SO_STEERING_TOKEN"] = token
        for channel in ("sms", "email"):
            fields = (
                dict(
                    sid="AC" + "b" * 32, number="+15555550101", recipient="+15555550102"
                )
                if channel == "sms"
                else dict(
                    smtp="example.org",
                    smtp_port="465",
                    imap="example.org",
                    imap_port="993",
                    account="me@example.org",
                    recipient="you@example.org",
                )
            )
            phone.configure(
                self.db, dict(channel=channel, secret="fixture-password", **fields)
            )
            auth = "\nAUTH " + token if channel == "email" else ""
            now = time.time()
            rows = [
                ("1", now - 2000, "TASK too old" + auth),
                ("2", now, "TASK " + channel + auth),
                ("3", now, "STATUS" + auth),
            ]
            if channel == "email":
                rows.append(("4", now, "TASK forged"))
            with (
                patch("sovereign.phone.inbox", return_value=rows),
                patch("sovereign.phone.send") as send,
            ):
                gateway.poll(self.db, channel)
                gateway.poll(self.db, channel)
                self.assertEqual(send.call_count, 2)
        self.assertCountEqual(
            [c["title"] for c in kanban.cards(self.db)], ["email", "sms"]
        )

    def test_signed_bridge(self):
        key = "s" * 32
        os.environ["SO_BRIDGE_SECRET"] = key
        ts = str(int(time.time()))
        body = b"TASK signed"
        headers = {
            "X-Timestamp": ts,
            "X-Signature": hmac.new(
                key.encode(), ts.encode() + b"." + body, hashlib.sha256
            ).hexdigest(),
        }
        with self.assertRaises(PermissionError):
            gateway.bridge(self.db, b"PAUSE", headers)
        self.assertIn("created", gateway.bridge(self.db, body, headers))
        self.assertIsNone(gateway.bridge(self.db, body, headers))


class Upgrade(Workspace):
    populated = False

    def test_existing_tasks_legacy_chats_and_receipts(self):
        for action in ("shortlist", "stage", "external_write"):
            submit(
                self.db,
                goal="work",
                title=action,
                evidence="input",
                step="check",
                kind="portfolio",
                action=action,
            )
        cycle(self.db, self.cfg)
        for row in list(queue(self.db)):
            decide(self.db, self.cfg, [row["action_id"]], True)
        self.db.execute("INSERT INTO conversations VALUES(1,'old',1)")
        mid = message(self.db, 1, "user", "old goal")
        self.db.execute("DELETE FROM staged")
        self.db.execute("DELETE FROM cards")
        self.db.execute("PRAGMA user_version=0")
        with closing(connect(self.cfg)) as restored:
            kanban.change(restored, dict(action="goal", message=mid))
            self.assertEqual(
                {c["title"]: c["state"] for c in kanban.cards(restored)},
                {
                    "shortlist": "done",
                    "stage": "blocked",
                    "external_write": "blocked",
                    "old goal": "backlog",
                },
            )
        with closing(connect(self.cfg)) as again:
            self.assertEqual(len(kanban.cards(again)), 4)
            self.assertFalse(again.execute("PRAGMA foreign_key_check").fetchall())

    def test_stop_between_claim_and_execution(self):
        from sovereign.supervisor import claim, execute

        run = claim(self.db, self.cfg, False)
        gateway.command(self.db, "PAUSE")
        gateway.command(self.db, "RESUME")
        with patch("sovereign.supervisor.hunt") as hunt:
            execute(self.db, self.cfg, run, None)
            hunt.assert_not_called()
        self.assertEqual(self.one("SELECT status FROM runs"), "interrupted")
