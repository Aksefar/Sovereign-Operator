"""Optional, self-contained Chromium check. Use python -m unittest tests.browser_smoke."""

import json
import shutil
from dataclasses import replace

from playwright.sync_api import expect, sync_playwright

from sovereign.web import PAGES, server
from tests.test_interfaces import serving
from tests.test_operator import Workspace


class Browser(Workspace):
    def test_cockpit(self):
        path = self.cfg.home / "demo.json"
        leads = json.loads(self.cfg.leads.read_text())
        leads[0]["evidence"] = "<script>window.compromised=true</script>"
        path.write_text(json.dumps(leads))
        cfg = replace(self.cfg, leads=path)
        with serving(server(cfg, 0)) as host, sync_playwright() as pw:
            base = "http://" + host
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            errors = []
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(7000)
            page.goto(base)
            page.get_by_role("button", name="Run cycle").click()
            expect(page.locator("#pending")).to_have_text("9", timeout=12000)
            page.get_by_label("All agents").select_option("Research Analyst")
            page.get_by_label("All severities").select_option("info")
            page.get_by_label("All models").select_option("Local rules")
            expect(page.locator("#feed .event")).to_have_count(3)
            page.locator("#feed .event").first.click()
            expect(page.locator("dialog")).to_contain_text("Session #0001")
            page.keyboard.press("Escape")
            page.goto(base + "/approvals")
            page.locator(".action details summary").nth(3).click()
            expect(page.locator(".action").nth(3)).to_contain_text("<script>")
            self.assertFalse(page.evaluate("Boolean(window.compromised)"))
            page.get_by_role("button", name="Approve", exact=True).first.click()
            expect(page.locator(".action")).to_have_count(8)
            page.get_by_role("button", name="Reject").first.click()
            expect(page.locator("#pending")).to_have_text("7")
            page.goto(base + "/workspace")
            page.get_by_role("button", name="results.json").first.click()
            expect(page.locator("dialog pre")).to_contain_text('"tests": 2')
            page.goto(base + "/models/new")
            page.get_by_label("Registry ID").fill("demo")
            page.get_by_label("Model name").fill("test-model")
            page.get_by_role("button", name="Register model").click()
            page.get_by_role("button", name="Enable inference").click()
            expect(page.get_by_role("button", name="Disable")).to_be_visible()
            page.goto(base + "/settings")
            page.get_by_label("Daily cycles").fill("55")
            page.get_by_role("button", name="Save settings").click()
            expect(page.locator("#toast")).to_contain_text("saved")
            page.reload()
            expect(page.get_by_label("Daily cycles")).to_have_value("55")
            page.set_viewport_size({"width": 390, "height": 844})
            for view in PAGES:
                page.goto(base + view)
                page.wait_for_selector("h1")
                self.assertTrue(
                    page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                    view,
                )
            page.get_by_label("Toggle navigation").click()
            expect(page.get_by_role("navigation")).to_be_visible()
            self.assertEqual(errors, [])
            browser.close()


class FirstLaunch(Workspace):
    populated = False

    def test_submit_review_and_model_wizard(self):
        from tests.http_fixtures import endpoints

        with (
            serving(server(self.cfg, 0)) as host,
            endpoints() as (api, records),
            sync_playwright() as pw,
        ):
            base = "http://" + host
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(7000)
            page.goto(base)
            expect(page.locator(".next")).to_contain_text("No pending directives")
            expect(page.locator(".event, .priority, .run")).to_have_count(0)
            page.get_by_role("button", name="New task").click()
            for name, text in (
                ("Goal", "goal from user"),
                ("Task title", "request from user"),
                ("Evidence or source", "a source"),
                ("Requested next step", "requested action"),
            ):
                page.get_by_label(name, exact=True).fill(text)
            page.get_by_label("Approval scope").select_option("spend")
            page.get_by_role("button", name="Queue task").click()
            expect(page.locator("dialog")).not_to_be_visible()
            page.goto(base + "/tasks")
            expect(page.locator(".lane.queued")).to_contain_text("request from user")
            page.goto(base)
            page.get_by_role("button", name="Run cycle").click()
            expect(page.locator("#pending")).to_have_text("1")
            page.locator(".priority").click()
            expect(page.locator("dialog")).to_contain_text("requested action")
            expect(page.locator("dialog")).not_to_contain_text("NaN")
            page.goto(base + "/approvals")
            expect(page.locator(".action")).to_have_count(1)
            page.get_by_role("button", name="Approve handoff").click()
            expect(page.locator(".action")).to_have_count(0)
            page.goto(base + "/brief")
            expect(page.locator("#view")).to_contain_text("No active candidates")
            page.goto(base + "/models")
            page.get_by_role("button", name="Add Model").click()
            expect(page.locator("dialog")).to_be_visible()
            provider = page.get_by_label("Provider", exact=True)
            provider.select_option("openai")
            expect(page.locator("#login")).to_be_visible()
            provider.select_option("anthropic")
            expect(page.get_by_label("Base URL")).to_have_value(
                "https://api.anthropic.com/v1"
            )
            provider.select_option("openai_compatible")
            page.get_by_label("Registry ID").fill("private")
            page.get_by_label("Provider label").fill("Private service")
            page.get_by_label("Base URL").fill(api)
            key = page.get_by_label("API key", exact=True)
            expect(key).to_have_attribute("type", "password")
            key.fill("private-fixture-key")
            page.get_by_role("button", name="Load models").click()
            expect(page.locator("#catalog option")).to_have_count(1)
            page.get_by_label("Model name").fill("custom")
            page.get_by_label("coding", exact=True).check()
            page.get_by_role("button", name="Register model").click()
            expect(page.locator(".grid")).to_contain_text("Private service")
            self.assertNotIn("private-fixture-key", page.content())
            page.get_by_role("button", name="Test connection").click()
            expect(page.locator("#toast")).to_contain_text(
                "Available in provider catalog"
            )
            page.get_by_role("button", name="Edit limits").click()
            page.get_by_label("Daily token limit").fill("4321")
            page.get_by_role("button", name="Save limits").click()
            expect(page.locator(".grid")).to_contain_text("4,321 left")
            self.assertEqual([r[0] for r in records], ["/v1/models"] * 2)
            self.assertEqual(errors, [])
            browser.close()
