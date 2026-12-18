"""Host-side policy. No model or skill can select a secret, endpoint or executable."""

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .privacy import MASK, clean_data, redact
from .providers import NoRedirect


class ToolError(ValueError):
    pass


def service_url(name):
    if not re.fullmatch("[A-Z][A-Z0-9_]{0,40}", name):
        raise ToolError("Invalid service alias.")
    url = os.getenv(f"SO_SERVICE_{name}_URL", "")
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.query
        or u.fragment
        or "\\" in url
        or not url.isprintable()
        or redact(url) != url
    ):
        raise ToolError("Configure a fixed HTTPS endpoint for this service.")
    return url


def service(name):
    # This function is called only after approval. Return no raw headers or response data.
    url = service_url(name)
    prefix = f"SO_SERVICE_{name}_"
    token = os.getenv(prefix + "TOKEN")
    cookie = os.getenv(prefix + "COOKIE")
    if bool(token) == bool(cookie):
        raise ToolError("Configure exactly one service token or cookie.")
    headers = (
        {"Authorization": "Bearer " + token} if token else {"Cookie": cookie or ""}
    )
    with build_opener(NoRedirect).open(
        Request(url, headers=headers), timeout=10
    ) as response:
        if not 200 <= response.status < 300:
            raise ToolError("Service request failed.")
        return f"{name} · HTTP {response.status}"


def allowed_host(url, hosts):
    try:
        target = urlsplit(url)
        return bool(
            target.hostname
            and target.scheme in ("https", "http")
            and target.username is None
            and "\\" not in url
            and (not hosts or target.hostname.casefold() in hosts)
        )
    except ValueError:
        return False


def allowlist(settings, key):
    return {s.strip().casefold() for s in settings.get(key, "").split(",") if s.strip()}


def critic(name, args, group, settings):
    if clean_data(args) != args or any(MASK in str(v) for v in args.values()):
        raise ToolError(
            "Remove credentials from tool arguments. Use a configured service alias."
        )
    if settings.get("backend") == "sandbox_workspace" and group not in (
        "read",
        "execution",
    ):
        raise ToolError(
            "Workspace sandbox blocks all browser, service and OS input actions."
        )
    if name == "service.get":
        service_url(args["alias"])
    if name == "browser.navigate" and not allowed_host(
        args["url"], allowlist(settings, "hosts")
    ):
        raise ToolError("Browser destination is outside the allowlist.")
    if name == "browser.fill" and re.search(
        "password|passwd|secret|token|cc-number|one-time-code", args["selector"], re.I
    ):
        raise ToolError("Credential and payment entry is blocked.")
    if name == "desktop.hotkey" and args["keys"].lower() in {
        "win+r",
        "winleft+r",
        "command+space",
        "ctrl+alt+delete",
        "alt+f4",
        "alt+tab",
        "ctrl+shift+esc",
    }:
        raise ToolError("System shortcut blocked by Critic Gate.")
    if name == "desktop.type" and any(ord(c) < 32 for c in args["text"]):
        raise ToolError("Control characters require separate actions.")


def foreground(point=None):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        user = ctypes.windll.user32
        kernel = ctypes.windll.kernel32
        user.GetForegroundWindow.restype = wintypes.HWND
        kernel.OpenProcess.restype = wintypes.HANDLE
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(
            wintypes.HWND(user.GetForegroundWindow()), ctypes.byref(pid)
        )
        if point is not None:
            user.WindowFromPoint.restype = wintypes.HWND
            target = user.WindowFromPoint(wintypes.POINT(*point))
            other = wintypes.DWORD()
            user.GetWindowThreadProcessId(wintypes.HWND(target), ctypes.byref(other))
            if not target or other.value != pid.value:
                raise OSError
        handle = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))
        try:
            path = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path))
            if not kernel.QueryFullProcessImageNameW(
                handle, 0, path, ctypes.byref(size)
            ):
                raise OSError
            return Path(path.value).name
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == "darwin":
        if point is not None:
            import Quartz
            from AppKit import NSWorkspace

            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            windows = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly, 0
            )
            for win in windows:
                bounds = win[Quartz.kCGWindowBounds]
                if (
                    bounds["X"] <= point[0] < bounds["X"] + bounds["Width"]
                    and bounds["Y"] <= point[1] < bounds["Y"] + bounds["Height"]
                ):
                    if win[Quartz.kCGWindowOwnerPID] == front.processIdentifier():
                        return front.localizedName()
                    break
            raise OSError
        return subprocess.check_output(
            [
                "/usr/bin/osascript",
                "-e",
                'tell application "System Events" to get name of first application process whose frontmost is true',
            ],
            timeout=2,
            text=True,
        ).strip()
    from Xlib import X, display

    d = display.Display()
    try:
        active = d.screen().root.get_full_property(
            d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType
        )
        window = d.create_resource_object("window", active.value[0])
        if point is not None:
            root = d.screen().root
            current = root
            # Descend through the window manager's decorative frames.
            for _ in range(16):
                current = current.translate_coords(root, *point).child
                if not current:
                    raise OSError
                if current.id == window.id:
                    break
            else:
                raise OSError
        pid = window.get_full_property(
            d.intern_atom("_NET_WM_PID"), X.AnyPropertyType
        ).value[0]
        return Path(f"/proc/{int(pid)}/exe").readlink().name
    finally:
        d.close()


def check_app(apps, point=None):
    if apps:
        try:
            if foreground(point).casefold() in apps:
                return
        except Exception:
            pass
        raise ToolError("Cannot verify an allowed foreground app.")
