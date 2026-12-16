"""Bounded smoke test of the packaged Qt shell, local API and window shutdown."""

import os
import threading
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMainWindow

from sovereign.config import load
from sovereign.desktop import launch
from sovereign.store import connect, status


def smoke():
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, SO_MODELS=str(Path(tmp) / "models.yaml")),
    ):
        cfg = load("config.toml", tmp)
        with closing(connect(cfg)) as db:
            app = QApplication(["Sovereign Operator smoke test"])
            stop = threading.Event()
            ready = []

            def check():
                windows = [
                    w for w in app.topLevelWidgets() if isinstance(w, QMainWindow)
                ]
                if not windows:
                    return
                window = windows[0]

                def inspect(value):
                    if value and not ready and status(db)["daemon_state"] == "running":
                        ready.append(True)
                        window.close()

                window.centralWidget().page().runJavaScript(
                    """(() => {
                        if (document.querySelector('h1')?.textContent !== 'Mission Control'
                            || document.querySelector('#live')?.textContent !== 'Connected') return false;
                        document.querySelector('[data-action="add-model"]')?.click();
                        return Boolean(document.querySelector('dialog[open] input[type="password"]'));
                    })()""",
                    inspect,
                )

            timer = QTimer()
            timer.timeout.connect(check)
            timer.start(200)
            QTimer.singleShot(15000, app.quit)
            launch(cfg, 0, stop)
            timer.stop()
            assert ready, "Desktop did not render the connected cockpit"
            assert stop.is_set() and status(db)["daemon_state"] == "stopped"
            assert not status(db)["recent"]
            print(
                "Connected Qt window opened Add Model and closed cleanly. No idle runs."
            )


if __name__ == "__main__":
    smoke()
