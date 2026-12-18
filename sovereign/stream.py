"""Incremental OpenAI/compatible SSE, Anthropic SSE and Ollama NDJSON."""

import base64
import http.client
import json
import os
import queue
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .privacy import clean_data, redact
from .providers import NoRedirect, ProviderError, auth, decode
from .registry import LOCAL
from .tools import check


def payload(m, system, messages, limit, image=None):
    provider = m["provider"]
    prefix = "" if urlsplit(m["base_url"]).path else "/v1"
    system = redact(system)
    messages = clean_data(messages)
    data = dict(model=m["model_name"], messages=messages, stream=True)
    if provider == "anthropic":
        path = prefix + "/messages"
        data.update(system=system, max_tokens=limit)
    else:
        messages.insert(0, dict(role="system", content=system))
        if provider == "ollama":
            path = "/api/chat"
            data["options"] = dict(num_predict=limit)
        else:
            path = prefix + "/chat/completions"
            if provider == "openai":
                data.update(
                    max_completion_tokens=limit, stream_options=dict(include_usage=True)
                )
            else:
                data.update(max_tokens=limit, stream_options=dict(include_usage=True))
    if image:
        encoded = base64.b64encode(image).decode()
        if provider == "ollama":
            messages[-1]["images"] = [encoded]
        else:
            block = (
                dict(
                    type="image",
                    source=dict(type="base64", media_type="image/jpeg", data=encoded),
                )
                if provider == "anthropic"
                else dict(
                    type="image_url",
                    image_url=dict(url="data:image/jpeg;base64," + encoded),
                )
            )
            messages[-1]["content"] = [
                dict(type="text", text=messages[-1]["content"]),
                block,
            ]
    return path, data


def chunks(provider, obj, usage):
    if obj.get("error"):
        kind = str(obj["error"]).lower()
        if "quota" in kind or "credit balance" in kind:
            raise ProviderError("quota", 3600)
        if "rate_limit" in kind:
            raise ProviderError("HTTP 429", 60)
        raise ProviderError("stream error")
    if provider == "ollama":
        usage.update(
            prompt_tokens=obj.get("prompt_eval_count"),
            completion_tokens=obj.get("eval_count"),
        )
        return obj.get("message", {}).get("content", "")
    if provider == "anthropic":
        usage.update(obj.get("message", {}).get("usage") or {})
        usage.update(obj.get("usage") or {})
        if obj.get("content"):
            return "".join(
                part["text"] for part in obj["content"] if part["type"] == "text"
            )
        return obj.get("delta", {}).get("text", "")
    usage.update(obj.get("usage") or {})
    for choice in obj.get("choices", []):
        return (choice.get("delta") or choice.get("message") or {}).get("content") or ""
    return ""


def stream(m, system, messages, cfg, emit, stop, image=None):
    """Keep control of the turn even while the provider is blocked in a socket read."""
    updates: queue.Queue = queue.Queue(maxsize=8)

    def push(item):
        while not stop.is_set():
            try:
                updates.put(item, timeout=0.1)
                return
            except queue.Full:
                continue
        raise InterruptedError

    def read():
        try:
            check(stop)
            result = receive(m, system, messages, cfg, push, stop, image)
        except Exception as exc:
            result = exc
        if not stop.is_set():
            try:
                push(result)
            except InterruptedError:
                pass

    threading.Thread(target=read, daemon=True, name="model-stream").start()
    while True:
        check(stop)
        try:
            item = updates.get(timeout=0.08)
        except queue.Empty:
            continue
        if isinstance(item, Exception):
            raise item
        if isinstance(item, tuple):
            return item
        emit(item)


def receive(m, system, messages, cfg, emit, stop, image):
    path, data = payload(m, system, messages, cfg.output_tokens, image)
    req = Request(m["base_url"] + path, json.dumps(data).encode(), auth(m))
    local = urlsplit(m["base_url"]).hostname in LOCAL
    opener = build_opener(NoRedirect, *([ProxyHandler({})] if local else []))
    deadline = time.monotonic() + cfg.timeout
    try:
        response = opener.open(req, timeout=cfg.timeout)
    except HTTPError as exc:
        with exc:
            decode(exc)
    with response:
        total = 0
        usage: dict[str, Any] = {}
        text = ""
        key = os.getenv(m["api_key_env"]) if m["api_key_env"] else None
        finished = False
        sse = False
        obj = {}
        while raw := response.readline(262145):
            check(stop)
            total += len(raw)
            if total > 2**21 or time.monotonic() > deadline:
                raise ProviderError("response limit")
            raw = raw.strip()
            if not raw or raw.startswith((b":", b"event:", b"id:")):
                continue
            if raw.startswith(b"data:"):
                raw = raw[5:].strip()
                sse = True
            if raw == b"[DONE]":
                finished = True
                break
            obj = json.loads(raw)
            if obj.get("done") or obj.get("type") == "message_stop":
                finished = True
            chunk = chunks(m["provider"], obj, usage)
            if chunk:
                text += chunk
                if len(text) > 64000:
                    raise ProviderError("oversized response")
                if key:
                    text = text.replace(key, "••••••••")
                if not text.lstrip().startswith(("{", "```json")):
                    emit(redact(text))
        if (
            not text.strip()
            or (sse and not finished)
            or (m["provider"] == "ollama" and obj.get("done") is False)
        ):
            raise ProviderError("incomplete response")
    fields = (
        ("input_tokens", "output_tokens")
        if m["provider"] == "anthropic"
        else ("prompt_tokens", "completion_tokens")
    )
    prompt, completion = (usage.get(k) for k in fields)
    if (
        type(prompt) is int
        and type(completion) is int
        and 0 <= prompt <= 10**9
        and 0 <= completion <= 10**9
        and prompt + completion
    ):
        return redact(text), (prompt, completion)
    return redact(text), None


ERRORS = (
    OSError,
    http.client.HTTPException,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RecursionError,
)
