"""Non-streaming, text-only inference. Never follow redirects with credentials."""

import http.client
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .privacy import redact


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class CatalogError(ValueError):
    """Sanitized operator-visible failure with no provider body."""


class ProviderError(Exception):
    def __init__(self, reason, wait=0):
        self.reason = reason
        self.wait = wait


def decode(response):
    status = response.getcode()
    if status != 200:
        retry = response.headers.get("Retry-After", "")
        wait = int(retry) if retry.isdecimal() and len(retry) < 8 else 0
        if status in (400, 402, 429):
            body = response.read(32768)
            if (
                status == 402
                or b"insufficient_quota" in body
                or b"credit balance is too low" in body.lower()
            ):
                raise ProviderError("quota", 3600)
            if status == 429:
                wait = max(60, wait)
        raise ProviderError(f"HTTP {status}", wait)
    raw = response.read(262145)
    if len(raw) > 262144:
        raise ProviderError("oversized response")
    return json.loads(raw)


def request(base, path, payload, headers, timeout):
    data = json.dumps(payload).encode() if payload is not None else None
    method = "POST" if data else "GET"
    url = urlsplit(base)
    if url.scheme == "https":
        request = Request(base + path, data, headers, method=method)
        try:
            with build_opener(NoRedirect).open(request, timeout=timeout) as response:
                return decode(response)
        except HTTPError as error:
            with error:
                return decode(error)
    conn = http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)
    try:
        conn.request(method, url.path + path, data, headers)
        with conn.getresponse() as response:
            return decode(response)
    finally:
        conn.close()


def auth(m, secret=None):
    provider = m["provider"]
    headers = {"Content-Type": "application/json"}
    key = secret or (os.getenv(m["api_key_env"]) if m["api_key_env"] else None)
    if (
        not secret
        and m["api_key_env"].startswith("SO_PRIVATE_")
        and os.getenv(m["api_key_env"] + "_BASE_URL") != m["base_url"]
    ):
        raise ProviderError("credential destination mismatch")
    if m["api_key_env"] and not key:
        raise ProviderError("missing credential")
    if key:
        if not key.isascii() or not key.isprintable():
            raise ProviderError("invalid credential")
        if provider == "anthropic":
            headers["x-api-key"] = key
        else:
            headers["Authorization"] = "Bearer " + key
    if provider == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    return headers


def catalog(m, cfg, secret=None):
    """Read model metadata only. Don't run a prompt or trust error bodies."""
    base = m["base_url"]
    ollama = m["provider"] == "ollama"
    path = (
        "/api/tags" if ollama else ("/models" if urlsplit(base).path else "/v1/models")
    )
    try:
        headers = auth(m, secret)
        obj = request(base, path, None, headers, min(cfg.timeout, 8))
        results = obj["models" if ollama else "data"]
        names = [item["name" if ollama else "id"] for item in results]
        key = secret or os.getenv(m["api_key_env"])
        return sorted(
            {
                n
                for n in names
                if isinstance(n, str)
                and n.isprintable()
                and 0 < len(n) <= 256
                and not (key and key in n)
            }
        )
    except ProviderError as error:
        raise CatalogError(error.reason) from None
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
    ):
        raise CatalogError("Endpoint unreachable or invalid model catalog") from None


def check_model(db, cfg, model_id):
    row = db.execute("SELECT spec FROM models WHERE id=?", (model_id,)).fetchone()
    if not row:
        raise ValueError("Unknown model ID")
    model = json.loads(row[0])
    names = catalog(model, cfg)
    name = model["model_name"]
    return name in names or (
        model["provider"] == "ollama" and name + ":latest" in names
    )


def complete(m, prompt, cfg):
    provider = m["provider"]
    payload = dict(
        model=m["model_name"],
        messages=[dict(role="user", content=redact(prompt))],
        stream=False,
    )
    headers = auth(m)
    base = m["base_url"]
    prefix = "" if urlsplit(base).path else "/v1"
    if provider == "ollama":
        path = "/api/chat"
        payload["options"] = {"num_predict": cfg.output_tokens}
    elif provider == "anthropic":
        path = prefix + "/messages"
        payload["max_tokens"] = cfg.output_tokens
    else:
        path = prefix + "/chat/completions"
        field = (
            "max_completion_tokens"
            if provider == "openai" and m["source"] != "legacy"
            else "max_tokens"
        )
        payload[field] = cfg.output_tokens
    obj = request(base, path, payload, headers, cfg.timeout)
    if provider == "ollama":
        text = obj["message"]["content"]
        counts = obj.get("prompt_eval_count"), obj.get("eval_count")
    elif provider == "anthropic":
        text = " ".join(
            part["text"] for part in obj["content"] if part["type"] == "text"
        )
        usage = obj.get("usage") or {}
        counts = usage.get("input_tokens"), usage.get("output_tokens")
    else:
        text = obj["choices"][0]["message"]["content"]
        usage = obj.get("usage") or {}
        counts = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if not isinstance(text, str) or len(text) > 24000:
        raise ProviderError("invalid completion")
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    if not text:
        raise ProviderError("empty completion")
    measured = (
        all(type(n) is int and 0 <= n <= 10**9 for n in counts) and sum(counts) > 0
    )
    if m["api_key_env"]:
        key = os.getenv(m["api_key_env"])
        if key:
            text = text.replace(key, "••••••••")
    return redact(text), counts if measured else None
