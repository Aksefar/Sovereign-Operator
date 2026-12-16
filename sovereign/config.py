import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    home: Path
    leads: Path
    models_file: Path
    provider: str
    endpoint: str
    fast_model: str
    heavy_model: str
    board: str
    goals: list[dict]
    interval: int
    max_new_per_cycle: int
    max_cycles_per_day: int
    max_calls_per_day: int
    max_tokens_per_day: int
    output_tokens: int
    timeout: int
    point_value: int


def load(config=None, home=None):
    path = Path(config or os.getenv("SO_CONFIG", "config.toml")).resolve()
    with path.open("rb") as f:
        data = tomllib.load(f)
    for name in ("provider", "endpoint", "fast_model", "heavy_model"):
        if f"SO_{name.upper()}" in os.environ:
            data[name] = os.environ[f"SO_{name.upper()}"]
    data["leads"] = path.parent / data["leads"]
    data["models_file"] = Path(
        os.getenv("SO_MODELS", path.parent / "models.yaml")
    ).resolve()
    cfg = Settings(
        home=Path(home or os.getenv("SO_HOME", ".operator")).resolve(), **data
    )
    for name, low, high in [
        ("interval", 5, 604800),
        ("max_new_per_cycle", 1, 25),
        ("max_cycles_per_day", 1, 17280),
        ("max_calls_per_day", 0, 100000),
        ("max_tokens_per_day", 0, 10**9),
        ("output_tokens", 1, 4096),
        ("timeout", 1, 90),
        ("point_value", 0, 10000),
    ]:
        n = getattr(cfg, name)
        if type(n) is not int or not low <= n <= high:
            raise ValueError(f"{name} must be an integer in {low}..{high}")
    if cfg.provider not in ("offline", "ollama", "openai"):
        raise ValueError("Invalid provider")
    url = urlsplit(cfg.endpoint)
    if (
        url.scheme != "http"
        or url.hostname not in ("127.0.0.1", "localhost", "::1")
        or url.username is not None
        or not url.port
        or url.path.strip("/")
        or url.query
        or url.fragment
    ):
        raise ValueError("Use a loopback HTTP endpoint with explicit port and no path")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{0,80}", cfg.board):
        raise ValueError("Invalid board slug")
    if not cfg.goals or len(cfg.goals) > 50:
        raise ValueError("Define 1-50 goals")
    names = set()
    for g in cfg.goals:
        if (
            not isinstance(g["name"], str)
            or not g["name"].strip()
            or g["name"] in names
            or g["kind"] not in ("income", "portfolio")
            or not isinstance(g["keywords"], list)
            or not g["keywords"]
            or not all(isinstance(k, str) and k.strip() for k in g["keywords"])
        ):
            raise ValueError("Each goal needs a unique name, kind and keywords")
        names.add(g["name"])
    return cfg
