"""Model controls. Only explicitly requested metadata reads contact a provider."""

import shutil
import subprocess

from .providers import CatalogError, catalog, check_model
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


def setup(db, cfg, fields):
    """One-step registration. Presets are choices, never preinstalled entries."""
    import hashlib
    import os

    from .registry import OFFICIAL_KEYS, PROVIDERS
    from .router import roster

    provider = fields["provider"]
    secret = fields.get("api_key", "").strip()
    url = PROVIDERS[provider] or fields.get("base_url", "").strip().rstrip("/")
    if provider in OFFICIAL_KEYS and not (secret or os.getenv(OFFICIAL_KEYS[provider])):
        raise CatalogError("Paste an API key to connect this provider.")
    if provider == "ollama":
        url = "http://localhost:11434"
        secret = None
    spec = dict(
        provider=provider,
        base_url=url,
        enabled=True,
        capability_tier=fields.get("capability_tier")
        or ("fast" if provider == "ollama" else "frontier"),
    )
    if fields.get("discover") == "yes" and provider == "ollama":
        names = catalog(
            normalize(dict(spec, id="catalog", model_name="catalog"), web=True), cfg
        )
    else:
        presets = {"openai": "gpt-4.1", "anthropic": "claude-sonnet-4-6"}
        names = [fields.get("model_name", "").strip() or presets.get(provider, "")]
    sync(db, cfg)
    existing = {(m["base_url"], m["model_name"]) for m in roster(db)}
    added = []
    for name in names:
        if (url, name) in existing:
            continue
        key = hashlib.sha256((url + "\0" + name).encode()).hexdigest()[:16]
        add(
            db,
            dict(spec, id=provider + "-" + key, model_name=name),
            web=True,
            secret=secret,
        )
        added.append(name)
    return dict(added=added, found=len(names))
