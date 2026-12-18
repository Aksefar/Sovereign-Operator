"""Fresh workspaces, six views, stable forms and real browser control on loopback."""

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.sync_api import expect, sync_playwright

from sovereign.preferences import DEFAULTS
from sovereign.tools import Tools, chromium_path
from sovereign.web import PAGES, server
from tests.http_fixtures import endpoints
from tests.test_interfaces import serving
from tests.test_operator import Workspace


class BrowserWorkspace(Workspace):
    populated = False

    def setUp(self):
        browser = os.getenv("SO_CHROMIUM")
        super().setUp()
        if browser:
            os.environ["SO_CHROMIUM"] = browser


class Browser(BrowserWorkspace):
    def setUp(self):
        super().setUp()
        self.base = "http://" + self.enterContext(serving(server(self.cfg, 0)))
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(
            executable_path=chromium_path(), chromium_sandbox=True
        )
        self.addCleanup(browser.close)
        self.page = browser.new_page(
            viewport={"width": 1280, "height": 800}, color_scheme="dark"
        )
        self.page.set_default_timeout(5000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on(
            "console",
            lambda e: self.errors.append(e.text) if e.type == "error" else None,
        )
        self.page.goto(self.base)
        expect(self.page.locator("#live")).to_have_text("Connected")

    def tearDown(self):
        self.assertEqual(self.errors, [])
        super().tearDown()

    def test_board_drag_edit_and_delete(self):
        p = self.page
        p.get_by_role("link", name="Kanban").click()
        expect(p.locator(".lane")).to_have_count(6)
        expect(p.locator(".task")).to_have_count(0)
        p.get_by_text("New task").click()
        title = p.locator("dialog textarea")
        title.fill("Review changes")
        p.locator("dialog [name=priority]").select_option("high")
        p.get_by_label("Tags, separated by commas").fill("review, release")
        with p.expect_response("**/operator/state*"):
            title.focus()
        expect(title).to_be_focused()
        p.get_by_text("Create task").click()
        item = p.locator(".task")
        expect(item).to_contain_text("Review changes")
        item.drag_to(p.locator(".queued"))
        expect(p.locator(".queued .task")).to_have_count(1)
        p.reload()
        expect(p.locator(".queued .task")).to_contain_text("release")
        item.click()
        title.fill("Edited")
        p.get_by_text("Save changes").click()
        expect(item).to_contain_text("Edited")
        item.click()
        p.get_by_text("Delete task").click()
        p.get_by_text("Confirm deletion").click()
        expect(item).to_have_count(0)

    def test_chat_to_skill_trace_and_board(self):
        import json

        p = self.page
        p.locator("[data-quick=files]").click()
        p.get_by_role("button", name="Run", exact=True).click()
        expect(p.locator(".verified")).to_contain_text("Verified")
        with p.expect_download() as downloaded:
            p.get_by_role("link", name="JSON").click()
        events = json.loads(downloaded.value.path().read_bytes())["timeline"]
        self.assertEqual(events[-1]["result"], "passed")
        p.get_by_text("Save skill").click()
        p.get_by_label("Skill name").fill("Check workspace")
        p.get_by_role("button", name="Save", exact=True).click()
        p.get_by_text("Inspect & replay").click()
        p.get_by_text("JSON manifest").click()
        expect(p.locator("details").last).to_contain_text("sha256")
        p.get_by_role("button", name="Replay", exact=True).click()
        expect(p.locator(".verified")).to_contain_text("Verified")
        p.get_by_text("Add to Kanban").click()
        expect(p.locator(".done .task")).to_contain_text("Check workspace")
        p.locator(".task").click()
        p.get_by_text("Open chat").click()
        expect(p.locator("dialog")).not_to_be_visible()
        expect(p.locator("#session")).to_contain_text("Session #2")

    def test_theme_clean_navigation_and_stable_forms(self):
        p = self.page
        expect(p.locator("nav a")).to_have_count(6)
        expect(p.locator(".message")).to_have_count(0)
        expect(p.locator("html")).to_have_attribute("data-theme", "dark")
        p.locator("#theme").click()
        expect(p.locator("html")).to_have_attribute("data-theme", "light")
        p.reload()
        expect(p.locator("#live")).to_have_text("Connected")
        expect(p.locator("html")).to_have_attribute("data-theme", "light")
        p.get_by_role("button", name="Add Model").click()
        key = p.get_by_label("API key")
        expect(key).to_have_attribute("type", "password")
        key.fill("typing")
        p.mouse.move(10, 10)
        with p.expect_response("**/operator/state*"):
            p.mouse.move(20, 20)
        expect(key).to_be_focused()
        expect(key).to_have_value("typing")
        p.mouse.click(10, 10)
        expect(p.locator("dialog")).to_be_visible()
        p.keyboard.press("Escape")
        expect(p.locator("dialog")).not_to_be_visible()
        p.get_by_role("button", name="Add Model").click()
        p.mouse.click(10, 10)
        expect(p.locator("dialog")).not_to_be_visible()
        p.get_by_role("link", name="Settings").click()
        expect(p.get_by_text("Not configured", exact=True)).to_have_count(2)
        p.locator("[data-phone=email]").click()
        p.get_by_label("Mailbox address").fill("user@example.org")
        p.get_by_role("button", name="Cancel").click()
        p.get_by_role("link", name="Approvals").click()
        expect(p.get_by_text("No pending approvals")).to_be_visible()
        p.set_viewport_size({"width": 390, "height": 812})
        for path in PAGES:
            p.goto(self.base + path)
            expect(p.locator("#live")).to_have_text("Connected")
            self.assertTrue(
                p.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
            )
        p.keyboard.press("Escape")
        p.get_by_label("Toggle navigation").click()
        expect(p.get_by_role("navigation")).to_be_visible()

    def test_add_and_chat_with_real_http(self):
        p = self.page
        with endpoints() as (api, records):
            p.get_by_role("link", name="Models").click()
            p.get_by_role("button", name="Add Model").click()
            p.get_by_text("Custom OpenAI-Compatible").click()
            p.get_by_label("Base URL").fill(api)
            p.get_by_label("API key").fill("fixture-key")
            p.get_by_label("Model name").fill("custom")
            p.get_by_role("button", name="Save", exact=True).click()
            expect(p.locator("dialog")).not_to_be_visible()
            self.assertNotIn("fixture-key", p.content())
            p.get_by_role("button", name="Test connection").click()
            expect(p.locator("#toast")).to_have_text("Available in provider catalog")
            p.get_by_text("Edit limits").click()
            p.get_by_label("Daily token limit").fill("9876")
            p.get_by_text("Save limits").click()
            expect(p.locator(".row")).to_contain_text("9,876 left")
            p.get_by_role("link", name="Chat").click()
            p.locator("#prompt").fill("<script>window.compromised=true</script>")
            p.locator("#prompt").press("Enter")
            expect(p.locator(".message.assistant")).to_contain_text(
                "custom fixture response"
            )
            self.assertFalse(p.evaluate("Boolean(window.compromised)"))
            self.assertEqual(
                [x[0] for x in records], ["/v1/models", "/v1/chat/completions"]
            )
            p.get_by_role("button", name="New chat").click()
            expect(p.locator("#welcome")).to_be_visible()
            p.locator("#history button").click()
            expect(p.locator(".message.assistant")).to_contain_text(
                "custom fixture response"
            )

    def test_quick_browser_capture_is_approved_and_persisted(self):
        p = self.page
        p.get_by_role("link", name="Settings").click()
        switch = p.get_by_role("switch", name="Browser automation")
        switch.click()
        expect(switch).to_have_attribute("aria-checked", "true")
        p.get_by_role("link", name="Chat").click()
        with endpoints() as (api, records):
            p.get_by_role("button", name="Browser", exact=True).click()
            p.locator("dialog input[type=url]").fill(api + "/api/tags")
            p.get_by_role("button", name="Request approval").click()
            approve = p.get_by_role("button", name="Approve", exact=True)
            expect(approve).to_be_visible()
            self.assertEqual(records, [])
            approve.click()
            expect(p.locator(".tool .output")).to_contain_text(
                "local:latest", timeout=15000
            )
            expect(p.locator(".tool img")).to_be_visible()
            p.reload()
            p.locator(".tool img").click()
            expect(p.locator("dialog img")).to_be_visible()
            self.assertGreater(
                p.locator("dialog img").evaluate("img=>img.naturalWidth"), 0
            )
            p.keyboard.press("Escape")

    def test_approval_and_stop(self):
        p = self.page
        p.get_by_role("link", name="Settings").click()
        switch = p.get_by_role("switch", name="Writes, shell & scripts")
        switch.click()
        expect(switch).to_have_attribute("aria-checked", "true")
        p.get_by_role("link", name="Chat").click()
        for stop in (True, False):
            p.get_by_role("button", name="Files").click()
            p.locator("#tool").select_option("write")
            p.get_by_label("File name").fill("report")
            p.locator("dialog textarea").fill("reviewed")
            p.get_by_role("button", name="Request approval").click()
            expect(p.locator("#count")).to_have_text("1")
            if stop:
                p.keyboard.press("Control+Shift+F12")
                expect(p.locator(".tool")).to_contain_text("Stopped")
                self.assertFalse((self.cfg.home / "workspace/report").exists())
            else:
                p.get_by_role("link", name="Approvals").click()
                expect(p.locator(".approval")).to_contain_text("reviewed")
                p.get_by_role("button", name="Approve", exact=True).click()
                p.get_by_role("link", name="Chat").click()
                expect(p.locator(".tool").last).to_contain_text("Saved report")
                self.assertEqual(
                    (self.cfg.home / "workspace/report").read_text(), "reviewed"
                )


class BrowserTools(BrowserWorkspace):
    def test_playwright_navigation_form_and_screenshot(self):
        class Form(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"""<input id="name"><button onclick="document.querySelector('p').textContent=document.querySelector('input').value">Apply</button><p></p>"""
                )

        host = self.enterContext(serving(ThreadingHTTPServer(("127.0.0.1", 0), Form)))
        tools = Tools(self.cfg.home, threading.Event())
        self.addCleanup(tools.close)
        for action, args in [
            ("navigate", dict(url="http://" + host)),
            ("fill", dict(selector="#name", text="typed value")),
            ("click", dict(selector="button")),
            ("scrape", dict(selector="p")),
            ("screenshot", {}),
        ]:
            output, image = tools.dispatch(
                "browser." + action,
                args,
                DEFAULTS | dict(browser=True, hosts="127.0.0.1"),
                approved=True,
            )
            self.assertTrue(image.startswith(b"\xff\xd8"))
            if action == "scrape":
                self.assertIn("typed value", output)
