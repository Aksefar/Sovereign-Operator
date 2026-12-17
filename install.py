"""Cross-platform bootstrap. Run from install.sh or install.bat."""

import os
import subprocess
import sys
from pathlib import Path
from shutil import which


def main():
    if sys.version_info < (3, 11):
        sys.exit("Install Python 3.11 or newer, then rerun the installer.")
    os.chdir(Path(__file__).resolve().parent)
    os.umask(0o077)
    windows = os.name == "nt"
    python = Path(".venv") / ("Scripts/python.exe" if windows else "bin/python")
    if not python.is_file():
        print("Creating a private Python environment…", flush=True)
        subprocess.run([sys.executable, "-m", "venv", ".venv"], check=True)
    subprocess.run([python, "-c", "import sqlite3, tomllib"], check=True)
    subprocess.run(
        [
            python,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-r",
            "requirements-desktop.txt",
        ],
        check=True,
    )
    subprocess.run(
        [python, "-c", "from PySide6.QtWebEngineWidgets import QWebEngineView"],
        check=True,
    )
    if not (os.getenv("SO_CHROMIUM") or which("chromium") or which("chromium-browser")):
        subprocess.run([python, "-m", "playwright", "install", "chromium"], check=True)
    for src, dst in ((".env.example", ".env"), ("models.example.yaml", "models.yaml")):
        try:
            with Path(dst).open("xb") as target:
                target.write(Path(src).read_bytes())
        except FileExistsError:
            print(f"Keeping existing {dst}")
    subprocess.run([python, "-m", "sovereign", "init"], check=True)
    Path(".venv/operator-ready").touch()
    print("Ready. Start with", "start.bat" if windows else "./start.sh")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(
            f"Setup failed. Check Python 3.11+, venv, SQLite, Qt system libraries and network access. {error}"
        )
