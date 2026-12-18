"""Scoped local execution with the real command and script drivers."""

import os
import threading
from unittest.mock import Mock, patch

from sovereign.preferences import DEFAULTS
from sovereign.tools import ToolError, Tools, command, windows_command
from tests.test_operator import Workspace


class Dispatch(Workspace):
    populated = False

    def setUp(self):
        super().setUp()
        self.stop = threading.Event()
        self.tools = Tools(self.cfg.home, self.stop)
        self.addCleanup(self.tools.close)
        self.settings = DEFAULTS | dict(execution=True, browser=True, desktop=True)

    def test_scoped_commands_scripts_and_permissions(self):
        def run(tool, **kwargs):
            return self.tools.dispatch(tool, kwargs, self.settings, approved=True)[0]

        self.assertIn("Empty", run("list"))
        with self.assertRaises(ToolError):
            self.tools.dispatch("write", dict(path="x", text="y"), self.settings)
        with self.assertRaises(ToolError):
            self.tools.dispatch("list", {}, dict(read=False))
        for filename in (
            "/root",
            "../file",
            ".env",
            "sub/path",
            "C:\\test",
            "bad\nname",
        ):
            with self.assertRaises(ToolError):
                run("write", path=filename, text="blocked")
        with self.assertRaises(ToolError):
            run("shell", command="pwd && echo", path="")
        run("write", path="note", text="line two\nline one\n")
        self.assertEqual(
            self.tools.dispatch("read", {"path": "note"}, self.settings)[0],
            "line two\nline one\n",
        )
        self.assertIn("note", run("shell", command="ls", path=""))
        self.assertIn("line two", run("shell", command="cat", path="note"))
        self.assertEqual(
            run("script", code="input.toUpperCase()", input="abc"), '"ABC"'
        )
        self.assertEqual(run("script", code="typeof process", input=""), '"undefined"')
        if os.name != "nt":
            (self.cfg.home / "workspace/link").symlink_to(
                self.cfg.home / "sovereign.sqlite3"
            )
            with self.assertRaises(ToolError):
                run("read", path="link")
        self.stop.set()
        with self.assertRaises(InterruptedError):
            run("write", path="x", text="no")

    def test_windows_commands_are_fixed_and_preserve_file_input(self):
        root = self.cfg.home / "workspace"
        root.mkdir()
        (root / "note").touch()
        data = b"z\na\nb\nc\nd\ne\nf\ng\nh\ni\nj\n"
        for action, expected in {
            "pwd": str(root),
            "ls": "note",
            "cat": data.decode().rstrip(),
            "wc": "11 11 22",
            "head": data[:-2].decode().rstrip(),
            "tail": data[2:].decode().rstrip(),
            "sort": (data[2:] + data[:2]).decode().rstrip(),
        }.items():
            with self.subTest(action=action):
                result = command(root, windows_command(action), data, self.stop)
                self.assertEqual(result.rstrip(), expected)
        with self.assertRaises(KeyError):
            windows_command("cat && echo")

    def test_desktop_input_and_capture(self):
        driver = Mock()
        image = Mock(width=640, height=480)

        def save(buffer, **kwargs):
            buffer.write(b"image")

        image.save.side_effect = save
        with (
            patch.dict("sys.modules", pyautogui=driver),
            patch("PIL.ImageGrab.grab") as grab,
            patch.object(self.stop, "wait", return_value=False),
        ):
            grab.return_value.convert.return_value = image
            for op, params in [
                ("capture", {}),
                ("move", dict(x=12, y=21)),
                ("click", dict(x=1, y=4, button="left")),
                ("drag", dict(x=1, y=2, toX=5, toY=6)),
                ("scroll", dict(amount=-3)),
                ("type", dict(text="abc")),
                ("hotkey", dict(keys="ctrl+c")),
            ]:
                driver.KEYBOARD_KEYS = ["ctrl", "c"]
                name = "desktop." + op
                with self.assertRaises(ToolError):
                    self.tools.dispatch(name, params, self.settings)
                output, shot = self.tools.dispatch(
                    name, params, self.settings, approved=True
                )
                self.assertIn("640", output)
                self.assertEqual(shot, b"image")
            driver.click.assert_called_once_with(1, 4, button="left")
            driver.mouseUp.assert_called_once()
            driver.hotkey.assert_called_once_with("ctrl", "c")
            driver.scroll.assert_called_once_with(-3)
            self.assertEqual(driver.write.call_count, 3)
