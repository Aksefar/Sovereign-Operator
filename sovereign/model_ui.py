"""Private server-rendered controls. No API key values in forms or responses."""

import time
from html import escape

from .registry import PROVIDERS, TASKS, TIERS, add, sync, toggle
from .router import events, roster
from .store import usage


def options(values):
    return "".join(f"<option>{v}</option>" for v in values)


def form(token):
    return f"""<article><h2>Register a model</h2>
    <p>Enabling a model authorizes sending task data to that endpoint and using its token allowance.
    For remote endpoints, verify the host and provider billing limits first.</p>
    <form method="post" action="/models/add">
    <input type="hidden" name="token" value="{token}">
    <section><div>
    <label>Registry ID<input name="id" required maxlength="64"></label>
    <label>Provider<select name="provider">{options(PROVIDERS)}</select></label>
    <label>Model name<input name="model_name" required></label>
    <label>Base URL<input type="url" name="base_url" placeholder="Provider default"></label>
    <label>API key environment variable<input name="api_key_env" placeholder="Name only"></label>
    <small>Custom keys require a matching NAME_BASE_URL in the web environment.</small>
    </div><div>
    <label>Capability tier<select name="capability_tier">{options(TIERS)}</select></label>
    <label>Strengths (comma separated)<input name="strengths"></label><small>{", ".join(TASKS)}</small>
    <label>Priority<input type="number" name="priority" value="0" required></label>
    <label>UTC daily token limit<input type="number" name="daily_token_limit" min="0" value="32000" required></label>
    <label>Requests per minute<input type="number" name="rpm_limit" min="1" value="30" required></label>
    </div></section>
    <footer><label><input type="checkbox" name="enabled" value="yes"> Enable inference</label>
    <button>Register model</button></footer></form></article>"""


def controls(m, token, stamp):
    mid = escape(m["id"])
    wait = stamp(m["cooldown_until"]) if m["cooldown_until"] > time.time() else ""
    return f"""<article><span class="tag">{escape(m["status"])}</span>
    <h3>{mid} · {m["capability_tier"]}</h3>
    <p>{escape(m["provider"])} / {escape(m["model_name"])}<br>{escape(m["base_url"])}</p>
    <small>{", ".join(m["strengths"]) or "Generalist"} · Priority {m["priority"]}</small>
    <p><b>{m["remaining"]:,}</b> of {m["daily_token_limit"]:,} daily tokens left</p>
    <meter min="0" max="{max(1, m["daily_token_limit"])}" value="{m["remaining"]}"></meter>
    <p>Prompt {m["prompt_tokens"]:,} · Completion {m["completion_tokens"]:,} · Charged {m["tokens_used"]:,}
    <br>RPM {m["rpm"]} / {m["rpm_limit"]} · Calls {m["calls"]}</p>
    <small>{escape(m["last_error"] or "")} {wait}</small>
    <form method="post" action="/models/toggle"><input type="hidden" name="token" value="{token}">
    <input type="hidden" name="id" value="{mid}">
    <button name="enabled" value="{"no" if m["enabled"] else "yes"}">
    {"Disable" if m["enabled"] else "Enable inference"}</button></form></article>"""


def render_models(db, cfg, token, adding, style, stamp):
    sync(db, cfg)
    used = usage(db, time.time())
    cards = "".join(
        controls(m, token, stamp) for m in roster(db, output_tokens=cfg.output_tokens)
    )
    log = []
    for event in events(db):
        chain = " → ".join(
            event["fallback_chain_used"] + [event["chosen_model"] or "local template"]
        )
        log.append(f"""<article><small>{stamp(event["created"])} · {event["task_type"]} / {event["complexity"]}</small>
        <h3>{escape(chain)}</h3>{escape(event["reason"])}
        <p>{event["outcome"]} · {event["tokens_used"]:,} tokens
        {"(reservation)" if event["estimated"] and event["tokens_used"] else ""}</p></article>""")
    body = (
        form(token)
        if adding
        else f"""<p>Today · {used["tokens"]:,} / {cfg.max_tokens_per_day:,} global tokens ·
    {used["calls"]} / {cfg.max_calls_per_day} calls · Refreshes every 15 seconds</p>
    <p>Enabling inference authorizes endpoint data sharing and potentially billable calls.</p>
    <section><div><h2>Model registry</h2>{cards or "No registered models. Using local templates."}</div>
    <div><h2>Recent routing</h2>{"".join(log) or "No routing events yet."}</div></section>"""
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Models · Sovereign Operator</title><style>{style}
    input:not([type=checkbox]),select,meter{{width:100%;padding:10px;margin-bottom:10px}}
    meter{{height:32px;padding:0}}label{{display:block}}</style>
    <header><div><h1>Sovereign Operator</h1><small>MODELS / UTC</small></div></header>
    <main><nav><a href="/">Approval queue</a><a href="/models">Models &amp; routing</a>
    <a href="/models/new">+ Add model</a></nav>{body}</main></html>"""


def change(db, cfg, path, fields):
    sync(db, cfg)
    data = {name: values[0] for name, values in fields.items() if name != "token"}
    if path == "/models/toggle":
        if data.get("enabled") not in ("yes", "no"):
            raise ValueError("Invalid toggle")
        toggle(db, data["id"], data["enabled"] == "yes")
        return
    for name in ("priority", "rpm_limit", "daily_token_limit"):
        data[name] = int(data[name])
    data["strengths"] = [
        s.strip() for s in data.get("strengths", "").split(",") if s.strip()
    ]
    data["enabled"] = data.get("enabled") == "yes"
    add(db, data, web=True)
