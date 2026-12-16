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
