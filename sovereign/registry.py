"""Model definitions and runtime overrides. Credentials stay in the environment."""

import json
import os
import re
import secrets
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

from .config import env_path
from .privacy import credential_names, redact
from .store import write

PROVIDERS = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "openai_compatible": "",
}
OFFICIAL_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
TIERS = ("fast", "balanced", "frontier")
TASKS = ("classification", "research", "coding", "reasoning", "drafting")
LOCAL = ("localhost", "127.0.0.1", "::1")
DEFAULTS: dict[str, Any] = dict(
    base_url="",
    provider_label="",
    api_key_env="",
    capability_tier="balanced",
    strengths=[],
    priority=0,
    daily_token_limit=32000,
    rpm_limit=30,
    enabled=False,
)


def normalize(spec, *, web=False):
    if not isinstance(spec, dict) or spec.keys() - (
        DEFAULTS.keys() | {"id", "provider", "model_name"}
    ):
        raise ValueError(
            "Invalid model fields. Supply an environment variable name for credentials."
        )
    m = DEFAULTS | spec
    for name in (
        "id",
        "model_name",
        "provider",
        "provider_label",
        "base_url",
        "api_key_env",
    ):
        if not isinstance(m.get(name), str) or not m[name].isprintable():
            raise ValueError(f"Invalid {name}")
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", m["id"])
        or not m["model_name"].strip()
        or len(m["model_name"]) > 256
        or len(m["provider_label"]) > 80
    ):
        raise ValueError("Invalid model ID or name")
    provider = m["provider"]
    if provider not in PROVIDERS or m["capability_tier"] not in TIERS:
        raise ValueError("Unknown provider or capability tier")
    if (
        type(m["enabled"]) is not bool
        or not isinstance(m["strengths"], list)
        or any(t not in TASKS for t in m["strengths"])
    ):
        raise ValueError("Invalid enabled flag or strengths")
    for name, lo, hi in [
        ("priority", -100000, 100000),
        ("daily_token_limit", 0, 10**9),
        ("rpm_limit", 1, 100000),
    ]:
        if type(m[name]) is not int or not lo <= m[name] <= hi:
            raise ValueError(f"Invalid {name}")
    base = m["base_url"] = (m["base_url"] or PROVIDERS[provider]).rstrip("/")
    url = urlsplit(base)
    if (
        not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or url.port == 0
        or "\\" in base
        or " " in base
        or not (
            url.scheme == "https" or (url.scheme == "http" and url.hostname in LOCAL)
        )
    ):
        raise ValueError(
            "Supply HTTPS or loopback HTTP without credentials, query or fragment"
        )
    official = OFFICIAL_KEYS.get(provider) if base == PROVIDERS[provider] else None
    key = m["api_key_env"] = m["api_key_env"] or official or ""
    if key and not re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,127}", key):
        raise ValueError("Expected an environment variable name")
    if key in OFFICIAL_KEYS.values() and key != official:
        raise ValueError(
            "Official credentials are restricted to their official endpoint"
        )
    # A browser must never be able to forward an arbitrary process secret to a URL.
    if web and key and key != official and os.getenv(key + "_BASE_URL") != base:
        raise ValueError("Pin the custom credential destination in the web environment")
    if key:
        credential_names.add(key)
    for field in ("model_name", "provider_label", "id", "base_url"):
        if redact(m[field]) != m[field]:
            raise ValueError("Credentials are not allowed in model metadata")
    return m


def from_file(cfg):
    try:
        with cfg.models_file.open("rb") as f:
            raw = f.read(262145)
    except FileNotFoundError:
        return None
    # Ignore only the byte-identical disabled catalog shipped by the web release.
    if (
        sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        == "d1630a6ce12cbeb3fd8e7ea4841b72cbde3119c6d7d06a459944b7fce0c6a489"
    ):
        return []
    if len(raw) > 262144:
        raise ValueError("Registry exceeds 256 KiB")
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("Install requirements.txt to read models.yaml") from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError:
        raise ValueError("Invalid models.yaml syntax") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"models"}
        or not isinstance(data["models"], list)
    ):
        raise ValueError("Expected a YAML mapping with a models list")
    specs = [normalize(item) for item in data["models"]]
    if len({m["id"] for m in specs}) != len(specs):
        raise ValueError("Duplicate model ID in YAML")
    return specs


def legacy(cfg):
    if cfg.provider == "offline":
        return []
    return [
        normalize(
            dict(
                id="legacy-" + tier,
                provider=cfg.provider,
                base_url=cfg.endpoint,
                model_name=name,
                capability_tier=tier,
                enabled=True,
                daily_token_limit=cfg.max_tokens_per_day,
            )
        )
        for tier, name in [("fast", cfg.fast_model), ("frontier", cfg.heavy_model)]
        if name
    ]


def sync(db, cfg):
    """Refresh file definitions, preserving explicit toggles across identical reads."""
    specs = from_file(cfg)
    source = "yaml" if specs is not None else "legacy"
    with write(db):
        credential_names.update(
            json.loads(row[0])["api_key_env"]
            for row in db.execute("SELECT spec FROM models WHERE source='managed'")
        )
        managed = {
            r[0] for r in db.execute("SELECT id FROM models WHERE source='managed'")
        }
        if specs is None:
            specs = [] if managed else legacy(cfg)
        desired = {m["id"]: m for m in specs}
        if managed & desired.keys():
            raise ValueError("YAML ID conflicts with a model added via CLI or web")
        for r in db.execute("SELECT id FROM models WHERE source!='managed'").fetchall():
            if r[0] not in desired:
                db.execute("DELETE FROM models WHERE id=?", (r[0],))
        for m in specs:
            db.execute(
                """INSERT INTO models VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                spec=excluded.spec,source=excluded.source,enabled=excluded.enabled
                WHERE models.spec!=excluded.spec OR models.source!=excluded.source""",
                (m["id"], source, json.dumps(m, sort_keys=True), m["enabled"]),
            )


def store_key(m, secret):
    """Pin a unique key to this exact URL. No credential values go into SQLite."""
    from dotenv import set_key

    if (
        not secret.isascii()
        or not secret.isprintable()
        or len(secret) > 4096
        or not secret.strip()
    ):
        raise ValueError("Invalid credential")
    path = env_path()
    if path.is_symlink():
        raise ValueError("Refusing to edit a symlink")
    path.touch(mode=0o600, exist_ok=True)
    name = "SO_PRIVATE_" + secrets.token_hex(12).upper() + "_API_KEY"
    for key, value in ((name + "_BASE_URL", m["base_url"]), (name, secret)):
        set_key(str(path), key, value, quote_mode="always")
        os.environ[key] = value
    m["api_key_env"] = name


def limits(db, model_id, daily_token_limit, rpm_limit):
    with write(db):
        row = db.execute("SELECT spec FROM models WHERE id=?", (model_id,)).fetchone()
        if not row:
            raise ValueError("Unknown model ID")
        normalize(
            dict(
                json.loads(row[0]),
                daily_token_limit=daily_token_limit,
                rpm_limit=rpm_limit,
            )
        )
        db.execute(
            "INSERT OR REPLACE INTO model_limits VALUES(?,?,?)",
            (model_id, daily_token_limit, rpm_limit),
        )


def add(db, spec, *, web=False, secret=None):
    if secret and spec.get("api_key_env"):
        raise ValueError("Use one credential source")
    m = normalize(spec, web=web)
    if secret and any(
        secret in m[field]
        for field in ("model_name", "id", "base_url", "provider_label")
    ):
        raise ValueError("Credentials are not allowed in model metadata")
    with write(db):
        db.execute("DELETE FROM models WHERE source='legacy'")
        if db.execute("SELECT 1 FROM models WHERE id=?", (m["id"],)).fetchone():
            raise ValueError("Model ID already exists")
        if secret:
            store_key(m, secret)
        db.execute(
            "INSERT INTO models VALUES(?,?,?,?)",
            (m["id"], "managed", json.dumps(m), m["enabled"]),
        )
    return m["id"]


def toggle(db, model_id, enabled=None):
    with write(db):
        row = db.execute(
            "UPDATE models SET enabled=coalesce(?,1-enabled) WHERE id=? RETURNING enabled",
            (enabled, model_id),
        ).fetchone()
        if not row:
            raise ValueError("Unknown model ID")
        return bool(row[0])
