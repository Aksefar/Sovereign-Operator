"""Model controls. Only explicitly requested metadata reads contact a provider."""

import shutil
import subprocess

from .providers import catalog, check_model
from .registry import add, limits, normalize, sync, toggle


def cli_status():
    program = shutil.which("codex")
    if not program:
        return "Codex CLI unavailable"
    try:
        result = subprocess.run(
            [program, "login", "status"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "Codex status unavailable"
    if result.returncode:
        return "No active CLI login confirmed"
    if b"chatgpt" in (result.stdout + result.stderr).lower():
        return "Codex signed in with ChatGPT"
    return "Codex CLI signed in"


def change(db, cfg, path, fields):
    sync(db, cfg)
    data = {name: values[0] for name, values in fields.items() if name != "token"}
    if path == "/models/toggle":
        if data.get("enabled") not in ("yes", "no"):
            raise ValueError("Invalid toggle")
        toggle(db, data["id"], data["enabled"] == "yes")
        return
    if path == "/models/limits":
        limits(db, data["id"], int(data["daily_token_limit"]), int(data["rpm_limit"]))
        return
    if path == "/models/cli-status":
        return dict(status=cli_status())
    if path == "/models/test":
        return dict(available=check_model(db, cfg, data["id"]))
    secret = data.pop("api_key", None)
    if path == "/models/catalog":
        m = normalize(dict(id="catalog", model_name="catalog", **data), web=True)
        return dict(names=catalog(m, cfg, secret))
    for name in ("priority", "rpm_limit", "daily_token_limit"):
        data[name] = int(data[name])
    data["strengths"] = [
        s.strip() for s in data.get("strengths", "").split(",") if s.strip()
    ]
    data["enabled"] = data.get("enabled") == "yes"
    add(db, data, web=True, secret=secret)
