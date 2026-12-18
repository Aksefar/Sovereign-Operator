"""Finite computer capabilities. Tool names and arguments never become shell syntax."""

import asyncio
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

# Permission and exact argument schema are shared by the planner, UI and dispatcher.
TOOLS = {
    "service.get": ("services", {"alias": "service name"}),
    "list": ("read", {}),
    "read": ("read", {"path": "file"}),
    "write": ("execution", {"path": "file", "text": "text"}),
    "shell": (
        "execution",
        {"command": "pwd|ls|cat|wc|sort|head|tail", "path": "file or empty"},
    ),
    "script": ("execution", {"code": "JavaScript expression", "input": "text"}),
    "browser.navigate": ("browser", {"url": "https:// or http://"}),
    "browser.click": ("browser", {"selector": "CSS"}),
    "browser.fill": ("browser", {"selector": "CSS", "text": "text"}),
    "browser.scrape": ("browser", {"selector": "CSS"}),
    "browser.screenshot": ("browser", {}),
    "desktop.capture": ("desktop", {}),
    "desktop.move": ("desktop", {"x": "integer", "y": "integer"}),
    "desktop.click": (
        "desktop",
        {"x": "integer", "y": "integer", "button": "left|right|middle"},
    ),
    "desktop.drag": (
        "desktop",
        {"x": "integer", "y": "integer", "toX": "integer", "toY": "integer"},
    ),
    "desktop.scroll": ("desktop", {"amount": "integer"}),
    "desktop.type": ("desktop", {"text": "text"}),
    "desktop.hotkey": ("desktop", {"keys": "keys joined by +"}),
}

RISKS = {
    "services": "Authenticated GET to the configured endpoint.",
    "execution": "Runs local code or changes workspace files.",
    "browser": "External site. May send data, submit forms or make purchases.",
    "desktop": "Live screen. May expose private data or control the focused app.",
}

MAX_FILE = 65536
BROWSER_AGENT = "SovereignOperatorAutomation"


if __name__ != "__main__":
    from .security import ToolError, allowed_host, allowlist, check_app, critic, service


def validate(name, args, settings):
    if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
        raise ToolError("Unknown tool or invalid arguments")
    group, schema = TOOLS[name]
    if not settings[group]:
        raise ToolError(f"Enable {group} access in Settings first.")
    if schema.keys() != args.keys():
        raise ToolError(f"Expected {name} arguments {', '.join(schema)}")
    for field, kind in schema.items():
        value = args[field]
        if kind == "integer":
            if type(value) is not int or not (
                -50 <= value <= 50 if field == "amount" else 0 <= value < 32768
            ):
                raise ToolError("Invalid coordinate or scroll amount")
        elif (
            not isinstance(value, str)
            or len(value.encode()) > 16000
            or "\0" in value
            or ("|" in kind and value not in kind.split("|"))
        ):
            raise ToolError(f"Invalid {field}")
    if name == "browser.navigate":
        url = urlsplit(args["url"])
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
        ):
            raise ToolError("Enter an HTTP(S) URL without credentials")
    if name == "desktop.type" and (
        len(args["text"]) > 1000 or not args["text"].isascii()
    ):
        raise ToolError("Desktop typing accepts up to 1,000 ASCII characters.")
    if "path" in args and (args["path"] or args.get("command") not in ("pwd", "ls")):
        check_filename(args["path"])
    critic(name, args, group, settings)
    return group


def check(stop):
    if stop.is_set():
        raise InterruptedError("Stopped")


def child_env():
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "LANG",
            "HOME",
            "USERPROFILE",
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "XAUTHORITY",
            "XDG_RUNTIME_DIR",
            "LOCALAPPDATA",
            "APPDATA",
        }
    }


def javascript(code, value):
    import quickjs

    context = quickjs.Context()
    context.set_memory_limit(16 * 1024 * 1024)
    context.set_time_limit(2)
    context.set("input", value)
    # No host objects, module loader or filesystem bindings.
    return context.eval("JSON.stringify((" + code + "\n))") or "undefined"


def command(root, cmd, data, stop):
    """Fixed executables, no interactive stdin, bounded time and kill on stop."""
    with subprocess.Popen(
        cmd,
        cwd=root,
        env=child_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        deadline = time.monotonic() + 5
        try:
            while time.monotonic() < deadline:
                check(stop)
                try:
                    output, _ = proc.communicate(data, timeout=0.1)
                    if proc.returncode:
                        raise ToolError(
                            "Command failed. Check syntax and resource limits."
                        )
                    return output[:MAX_FILE].decode("utf-8", "replace")
                except subprocess.TimeoutExpired:
                    data = None
            raise ToolError("Command timed out")
        finally:
            if proc.poll() is None:
                proc.kill()


def windows_command(action):
    # Run only fixed operations in an isolated interpreter. No PowerShell
    # startup or profile, and no workspace paths or file contents in code.
    scripts = {
        "pwd": "print(os.getcwd())",
        "ls": "print(*sorted(os.listdir()), sep=chr(10))",
        "cat": "sys.stdout.buffer.write(data)",
        "wc": "print(data.count(b'\\n'), len(data.split()), len(data))",
        "head": "sys.stdout.buffer.writelines(data.splitlines(True)[:10])",
        "tail": "sys.stdout.buffer.writelines(data.splitlines(True)[-10:])",
        "sort": "sys.stdout.buffer.writelines(line+b'\\n' for line in sorted(data.splitlines()))",
    }
    script = "import os, sys\ndata = sys.stdin.buffer.read()\n" + scripts[action]
    return [sys.executable, "-I", "-S", "-X", "utf8", "-c", script]


def shell(root, action, data, stop):
    if os.name == "nt":
        cmd = windows_command(action)
    else:
        cmd = [shutil.which(action, path=os.defpath) or "/usr/bin/" + action]
    return command(root, cmd, data, stop)


def check_filename(filename):
    # A single directory also rules out traversal via intermediate symlinks.
    if (
        not filename
        or filename.startswith(".")
        or filename.casefold().endswith((".key", ".pem", ".p12", ".secret"))
        or filename.casefold()
        in {
            "cookies.txt",
            "cookies.json",
            "credentials.json",
            "secrets.json",
            "id_rsa",
            "id_ed25519",
        }
        or any(c in filename for c in "/\\:")
        or not filename.isprintable()
        or len(filename) > 200
        or filename != filename.strip()
        or filename.endswith(".")
        or (os.name == "nt" and Path(filename).is_reserved())
    ):
        raise ToolError("Use a plain file name in the operator workspace.")


def file_path(root, filename):
    check_filename(filename)
    path = root / filename
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ToolError("Links and special files are blocked.")
    return path


def local(home, name, args, stop):
    root = home / "workspace"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.resolve() != root:
        raise ToolError("Workspace links are blocked.")
    if name == "list":
        return (
            "\n".join(sorted(p.name for p in root.iterdir())[:500]) or "Empty workspace"
        )
    if name == "script":
        return command(
            root,
            [sys.executable, "-I", str(Path(__file__).resolve())],
            json.dumps(args).encode(),
            stop,
        )
    if name == "shell" and args["command"] in ("pwd", "ls"):
        return shell(root, args["command"], b"", stop)
    path = file_path(root, args["path"])
    flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    if name == "write":
        import tempfile

        with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
            temp.write(args["text"].encode())
        try:
            check(stop)
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return "Saved " + path.name
    with os.fdopen(os.open(path, flags | os.O_RDONLY), "rb") as f:
        data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ToolError("File exceeds 64 KiB.")
    if name == "read":
        return data.decode("utf-8")
    return shell(root, args["command"], data, stop)


def desktop(name, args, stop, apps=()):
    import pyautogui as gui
    from PIL import ImageGrab

    if name != "desktop.capture" and stop.wait(3):
        raise InterruptedError
    check(stop)
    check_app(apps)
    point = (args.get("x"), args.get("y"))
    if point[0] is not None and not gui.onScreen(*point):
        raise ToolError("Point is off screen.")
    if apps and point[0] is not None:
        check_app(apps, point)
    if name == "desktop.move":
        gui.moveTo(*point)
    elif name == "desktop.click":
        check_app(apps, point)
        gui.click(*point, button=args["button"])
    elif name == "desktop.drag":
        if not gui.onScreen(args["toX"], args["toY"]):
            raise ToolError("Destination is off screen.")
        check_app(apps, (args["toX"], args["toY"]))
        gui.moveTo(*point)
        check(stop)
        check_app(apps, point)
        gui.mouseDown()
        try:
            for n in range(1, 21):
                check(stop)
                next_point = tuple(
                    round(point[i] + (args[k] - point[i]) * n / 20)
                    for i, k in enumerate(("toX", "toY"))
                )
                check_app(apps, next_point)
                gui.moveTo(*next_point, _pause=False)
                stop.wait(0.02)
        finally:
            gui.mouseUp()
    elif name == "desktop.scroll":
        if apps:
            check_app(apps, gui.position())
        gui.scroll(args["amount"])
    elif name == "desktop.type":
        for char in args["text"]:
            check(stop)
            check_app(apps)
            gui.write(char, interval=0.02, _pause=False)
    elif name == "desktop.hotkey":
        keys = args["keys"].lower().split("+")
        if not 1 <= len(keys) <= 5 or any(key not in gui.KEYBOARD_KEYS for key in keys):
            raise ToolError("Unknown key combination.")
        gui.hotkey(*keys)
    check(stop)
    check_app(apps)
    screen = ImageGrab.grab().convert("RGB")
    buf = io.BytesIO()
    screen.save(buf, format="JPEG", quality=75)
    return f"Screen {screen.width} × {screen.height}", buf.getvalue()


def chromium_path():
    return (
        os.getenv("SO_CHROMIUM")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )


class Browser:
    """One temporary browser per turn. Keep the same page across approved calls."""

    driver = browser = page = None
    hosts: frozenset[str] = frozenset()

    async def restrict(self, route):
        if not allowed_host(route.request.url, self.hosts):
            return await route.abort()
        # Playwright's continue_ can follow redirects without another route callback.
        response = await route.fetch(max_redirects=0, timeout=10000)
        if 300 <= response.status < 400:
            return await route.abort()
        await route.fulfill(response=response)

    async def close(self):
        try:
            if self.browser:
                await self.browser.close()
        finally:
            if self.driver:
                await self.driver.stop()

    async def action(self, name, args, headed):
        if not self.page:
            if name != "browser.navigate":
                raise ToolError("Navigate first in this turn.")
            from playwright.async_api import async_playwright

            self.driver = await async_playwright().start()
            self.browser = await self.driver.chromium.launch(
                headless=not headed,
                chromium_sandbox=True,
                executable_path=chromium_path(),
                env=child_env(),
                timeout=15000,
            )
            self.page = await self.browser.new_page(
                accept_downloads=False,
                service_workers="block",
                user_agent=f"Mozilla/5.0 AppleWebKit/537.36 Chrome/{self.browser.version} Safari/537.36 {BROWSER_AGENT}",
            )
            self.page.set_default_timeout(10000)
            if self.hosts:
                await self.page.context.route("**/*", self.restrict)
                await self.page.context.route_web_socket("**/*", lambda ws: ws.close())
        page = self.page
        if name != "browser.navigate":
            # Flush any navigations that arrived while the operator was reviewing.
            expected = page.url
            await page.title()
            if page.url != expected:
                raise ToolError("Page changed during approval. Request a new action.")
        if name == "browser.navigate":
            response = await page.goto(args["url"], wait_until="domcontentloaded")
            if response is not None and not response.ok:
                raise ToolError(f"Navigation failed (HTTP {response.status}).")
        elif name == "browser.click":
            await page.locator(args["selector"]).click()
        elif name == "browser.fill":
            field = page.locator(args["selector"])
            if await field.evaluate(
                """el => el.type === "password" || /password|cc-|one-time-code/.test(el.autocomplete || "")"""
            ):
                raise ToolError("Credential and payment entry is blocked.")
            await field.fill(args["text"])
        text = await page.locator(
            args["selector"] if name == "browser.scrape" else "body"
        ).inner_text()
        image = await page.screenshot(type="jpeg", quality=75, timeout=5000)
        from .privacy import redact

        return redact(page.url + "\n" + text)[:6000], image

    async def run(self, name, args, headed, stop):
        task = asyncio.create_task(self.action(name, args, headed))
        while not task.done():
            if stop.is_set():
                task.cancel()
                break
            await asyncio.wait({task}, timeout=0.08)
        try:
            return await task
        except asyncio.CancelledError:
            raise InterruptedError from None


class Tools:
    def __init__(self, home, stop, backends=None):
        self.home = home
        self.stop = stop
        self.browser = Browser()
        self.runner = asyncio.Runner()
        self.backends = {
            "local_desktop": self.workspace,
            "sandbox_workspace": self.workspace,
            "shell": self.workspace,
            "browser": self.browse,
            "os_input": self.os_input,
            "service": self.authenticated,
        }
        self.backends.update(backends or {})

    def workspace(self, name, args, settings):
        return local(self.home, name, args, self.stop), None

    def os_input(self, name, args, settings):
        return desktop(name, args, self.stop, allowlist(settings, "apps"))

    def authenticated(self, name, args, settings):
        return service(args["alias"]), None

    def browse(self, name, args, settings):
        hosts = allowlist(settings, "hosts")
        if self.browser.page and (
            hosts != self.browser.hosts
            or not allowed_host(self.browser.page.url, hosts)
        ):
            raise ToolError(
                "Browser policy or destination changed. Start another turn."
            )
        self.browser.hosts = frozenset(hosts)
        return self.runner.run(
            self.browser.run(name, args, settings["headed"], self.stop)
        )

    def close(self):
        try:
            self.runner.run(self.browser.close())
        finally:
            self.runner.close()

    def dispatch(self, name, args, settings, *, approved=False):
        group = validate(name, args, settings)
        if group != "read" and not approved:
            raise ToolError("Approval required.")
        check(self.stop)
        backend = {
            "browser": "browser",
            "desktop": "os_input",
            "services": "service",
        }.get(
            group,
            "shell" if name == "shell" else settings.get("backend", "local_desktop"),
        )
        return self.backends[backend](name, args, settings)


if __name__ == "__main__":
    params = json.loads(sys.stdin.buffer.read())
    sys.stdout.buffer.write(
        javascript(params["code"], params["input"]).encode()[:MAX_FILE]
    )
