"""Specialists return data only. No shell, generated code or model-selected URLs."""

import json
from urllib.parse import urlsplit
from urllib.request import build_opener

from .inputs import clean, identity, validate
from .policy import autopilot
from .providers import NoRedirect


def read_json(response, limit):
    if response.status != 200:
        raise ValueError(f"HTTP {response.status}")
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Response exceeds size limit")
    return json.loads(data)


@autopilot
def board_jobs(cfg):
    url = f"https://boards-api.greenhouse.io/v1/boards/{cfg.board}/jobs"
    with build_opener(NoRedirect).open(url, timeout=cfg.timeout) as response:
        jobs = read_json(response, 5_000_000)["jobs"]
    for job in jobs:
        title = clean(job["title"], 240)
        url = clean(job["absolute_url"], 900)
        if urlsplit(url).scheme != "https" or type(job["id"]) is not int:
            continue
        yield dict(
            kind="income",
            title=title,
            evidence=f"Unverified Greenhouse listing on {cfg.board} — {url}",
            project="text",
            step=url,
            actions=["shortlist"],
            board_id=f"{cfg.board}/{job['id']}",
        )


def score(cfg, lead):
    if "minutes" not in lead or not ("payoff" in lead or "points" in lead):
        return None
    return (
        (
            lead.get("payoff", 0) * lead.get("chance", 0)
            + cfg.point_value * lead.get("points", 0)
        )
        * 60
        / lead["minutes"]
    )


@autopilot
def hunt(cfg, db):
    with cfg.leads.open("rb") as f:
        data = f.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Local lead file exceeds 2 MB")
    leads = json.loads(data)
    if not isinstance(leads, list):
        raise ValueError("Expected an array of leads")
    for lead in leads:
        if "board_id" in lead:
            raise ValueError("board_id is reserved")
    if cfg.board and cfg.goals:
        leads.extend(board_jobs(cfg))
    candidates = {}
    eligible = set()
    for row in db.execute("SELECT * FROM inputs ORDER BY created"):
        key = row["key"]
        eligible.add(key)
        if not db.execute("SELECT 1 FROM findings WHERE key=?", (key,)).fetchone():
            candidates[key] = (key, row["goal"], validate(json.loads(row["lead"])))
    for lead in leads:
        validate(lead)
        title = lead["title"].casefold()
        for goal in cfg.goals:
            if goal["kind"] != lead["kind"] or not any(
                k.casefold() in title for k in goal["keywords"]
            ):
                continue
            key = identity(goal["name"], lead)
            eligible.add(key)
            if not db.execute("SELECT 1 FROM findings WHERE key=?", (key,)).fetchone():
                candidates[key] = (key, goal["name"], lead)
            break
    return eligible, sorted(
        candidates.values(),
        key=lambda x: -1 if (rate := score(cfg, x[2])) is None else rate,
        reverse=True,
    )[: cfg.max_new_per_cycle]


def facts(lead):
    # Never forward arbitrary extra fields from a private lead file.
    return {
        k: lead[k]
        for k in (
            "goal",
            "title",
            "kind",
            "evidence",
            "step",
            "minutes",
            "payoff",
            "chance",
            "points",
        )
        if k in lead
    }


@autopilot
def assess_match(lead, ask):
    return ask(
        "classification",
        "Label the opportunity type and its main verification risk in one sentence.",
        facts(lead),
        depth=1,
    )


@autopilot
def analyze(lead, ask, match):
    note = lead["title"] + " — " + lead["step"]
    if "payoff" in lead:
        expected = lead["payoff"] * lead["chance"]
        note += f" · Estimated gross ${expected:.2f}"
    if "points" in lead:
        note += f" · Portfolio value {lead['points']}/5"
    extra = ask(
        "research",
        "Critique feasibility, ROI assumptions and missing evidence in two sentences.",
        dict(facts(lead), unverified_classification=match),
        depth=4,
    )
    if match:
        note += " Unverified classification — " + match
    if extra:
        return note + " Unverified model analysis — " + extra
    return note


@autopilot
def draft(lead, ask):
    portfolio = lead["kind"] == "portfolio"
    instruction = (
        "Draft a short case study outline."
        if portfolio
        else "Draft a two-sentence pitch for this opportunity. No promises or invented facts."
    )
    result = ask("drafting", instruction, facts(lead), depth=1)
    if result:
        return "Unverified draft — " + result
    return lead["step"]
