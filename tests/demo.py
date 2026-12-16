"""Reproducible offline failover drill. Run with python -m tests.demo."""

import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.test_interfaces import serving
from tests.test_operator import ROOT


@contextmanager
def endpoints():
    records = []

    class Chat(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            name = payload["model"]
            records.append((self.path, name, payload, self.headers))
            if name in ("limited", "quota"):
                self.send_response(429)
                self.send_header("Retry-After", "95")
                self.end_headers()
                self.wfile.write(
                    b"insufficient_quota" if name == "quota" else b"try later"
                )
                return
            prompt, completion = 20, 5
            text = f"{name} fixture response"
            if self.path == "/api/chat":
                response = dict(
                    message=dict(content=text),
                    prompt_eval_count=prompt,
                    eval_count=completion,
                )
            elif self.path == "/v1/messages":
                response = dict(
                    content=[dict(type="text", text=text)],
                    usage=dict(input_tokens=prompt, output_tokens=completion),
                )
            else:
                if name == "capped":
                    # Simulate exactly consuming the configured budget in one request.
                    prompt = len(payload["messages"][0]["content"].encode()) + 256
                    completion = payload["max_completion_tokens"]
                response = dict(
                    choices=[dict(message=dict(content=text))],
                    usage=dict(prompt_tokens=prompt, completion_tokens=completion),
                )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

    with serving(ThreadingHTTPServer(("127.0.0.1", 0), Chat)) as host:
        yield "http://" + host, records


def model(url, name, tier="frontier", provider="openai", **kwargs):
    return dict(
        id=name,
        provider=provider,
        model_name=name,
        capability_tier=tier,
        base_url=url,
        enabled=True,
        **kwargs,
    )


def drill(single=False):
    with tempfile.TemporaryDirectory() as tmp, endpoints() as (url, records):
        registry = Path(tmp) / "models.yaml"
        specs = [model(url, "local", "fast", "ollama")]
        if not single:
            specs.extend(
                [
                    model(url, "capped", priority=30, daily_token_limit=1075),
                    model(url, "limited", priority=20),
                    model(url, "secondary", provider="anthropic", priority=10),
                ]
            )
        # JSON is a YAML subset. Only loopback endpoints are registered.
        registry.write_text(json.dumps({"models": specs}), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("SO_")}
        env.update(
            SO_ENV_FILE=str(Path(tmp) / ".env"),
            SO_MODELS=str(registry),
            SO_HOME=tmp,
            SO_PROVIDER="offline",
        )

        def cli(command):
            return subprocess.check_output(
                [sys.executable, "-m", "sovereign", command],
                cwd=ROOT,
                env=env,
                encoding="utf-8",
                timeout=30,
            )

        brief = cli("run-once")
        return dict(
            brief=brief,
            models=json.loads(cli("models")),
            routes=json.loads(cli("routes"))[::-1],
            pending=len(json.loads(cli("queue"))),
            calls=[r[1] for r in records],
        )


if __name__ == "__main__":
    for single in (False, True):
        report = drill(single)
        print("Single model" if single else "Mixed models")
        print(report["brief"] if not single else report["brief"].splitlines()[0])
        for r in report["routes"]:
            print(
                r["task_type"],
                r["chosen_model"],
                r["outcome"],
                r["reason"],
                r["fallback_chain_used"],
                r["tokens_used"],
            )
        print("Pending", report["pending"])
        for m in report["models"]:
            print(
                m["id"],
                m["status"],
                m["tokens_used"],
                "charged,",
                m["remaining"],
                "left",
            )
