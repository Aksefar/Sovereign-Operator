"""Private, single-origin Qt desktop shell. The scheduler and API share its lifetime."""

import os
import sys
import threading
from contextlib import closing

from .store import connect
from .supervisor import daemon
from .web import server


def launch(cfg, port, stop):
    if sys.platform == "linux" and not any(
        os.getenv(k) for k in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
    ):
        raise RuntimeError(
            "No desktop display. Use WSLg or a graphical login, or run python -m sovereign start for the browser dashboard."
        )
    from PySide6.QtCore import Qt, QTimer, QUrl
    from PySide6.QtGui import QIcon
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
            stop.set()
            httpd.shutdown()
            api.join()
            worker.join()
            window.close()
