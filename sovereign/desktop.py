"""Private, single-origin Qt desktop shell. The scheduler and API share its lifetime."""

import os
import sys
import threading
from contextlib import closing

from .store import connect
from .supervisor import daemon
from .web import server


def register_stop(window, halt):
    """Subscribe only to the stop chord on X11. Qt remains the focused fallback."""
    if sys.platform == "linux":
        from PySide6.QtCore import QTimer
        from Xlib import XK, X, display

        connection = display.Display()
        code = connection.keysym_to_keycode(XK.string_to_keysym("F12"))
        if not code:
            connection.close()
            raise RuntimeError("Missing F12 key mapping")
        root = connection.screen().root
        for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
            root.grab_key(
                code,
                X.ControlMask | X.ShiftMask | extra,
                False,
                X.GrabModeAsync,
                X.GrabModeAsync,
            )
        connection.sync()

        def dispatch():
            while connection.pending_events():
                event = connection.next_event()
                if event.type == X.KeyPress and event.detail == code:
                    halt()

        timer = QTimer(window)
        timer.timeout.connect(dispatch)
        timer.start(50)

        def release():
            timer.stop()
            connection.close()
    else:
        from pynput.keyboard import GlobalHotKeys

        listener = GlobalHotKeys({"<ctrl>+<shift>+<f12>": halt})
        listener.start()

        def release():
            listener.stop()
            listener.join(timeout=2)

    return release


def launch(cfg, port, stop):
    if sys.platform == "linux" and not any(
        os.getenv(k) for k in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
    ):
        raise RuntimeError(
            "No desktop display. Use WSLg or a graphical login, or run python -m sovereign start for the browser dashboard."
        )
    from PySide6.QtCore import Qt, QTimer, QUrl
    from PySide6.QtGui import QIcon, QKeySequence, QShortcut
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QMainWindow

    from .web import STATIC

    app = QApplication.instance() or QApplication(["Sovereign Operator"])
    app.setApplicationName("Sovereign Operator")
    app.setWindowIcon(QIcon(str(STATIC / "logo.svg")))

    def schedule():
        with closing(connect(cfg, False)) as worker_db:
            daemon(worker_db, cfg, stop)

    with server(cfg, port, stop) as httpd:
        origin = QUrl(f"http://127.0.0.1:{httpd.server_port}/")

        class LocalPage(QWebEnginePage):
            def acceptNavigationRequest(self, url, kind, main):
                return (url.scheme(), url.authority()) == (
                    origin.scheme(),
                    origin.authority(),
                )

            def createWindow(self, kind):
                return None

        window = QMainWindow()
        window.setWindowTitle("Sovereign Operator")
        size = app.primaryScreen().availableGeometry()
        window.resize(min(1440, size.width()), min(920, size.height()))
        view = QWebEngineView(window)
        page = LocalPage(view)
        for option in (
            "JavascriptCanOpenWindows",
            "LocalContentCanAccessFileUrls",
            "AllowRunningInsecureContent",
        ):
            page.settings().setAttribute(
                getattr(QWebEngineSettings.WebAttribute, option), False
            )
        view.setPage(page)
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        window.setCentralWidget(view)
        shortcut = QShortcut(QKeySequence("Ctrl+Shift+F12"), window)
        shortcut.activated.connect(httpd.operator.halt)
        release = None
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            try:
                release = register_stop(window, httpd.operator.halt)
            except Exception:
                print(
                    "Global stop shortcut unavailable. Use the window shortcut or Emergency stop.",
                    flush=True,
                )
        timer = QTimer(window)
        timer.timeout.connect(lambda: app.quit() if stop.is_set() else None)
        timer.start(200)
        api = threading.Thread(target=httpd.serve_forever, name="loopback-api")
        worker = threading.Thread(target=schedule, name="scheduler")
        api.start()
        worker.start()
        try:
            print(
                f"Sovereign Operator · {origin.toString()} · Close the window to stop",
                flush=True,
            )
            view.load(origin)
            window.show()
            app.exec()
        finally:
            httpd.operator.halt()
            stop.set()
            httpd.shutdown()
            api.join()
            worker.join()
            if release:
                release()
            window.close()
