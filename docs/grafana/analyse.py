"""Byg det lokale undervisningseksempel til PR #2 med Python 3.11+."""

import csv
import io
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parent
with (ROOT / "jobs.csv").open(encoding="utf-8") as file:
    jobs = list(csv.DictReader(file))

# Ét job er én kombination af operativsystem og Python-version.
runs = sorted({job["runde"] for job in jobs}, key=int)
assert runs == ["1", "2", "3", "4"] and len(jobs) == 16
labels = {"success": "Bestået", "failure": "Fejl", "cancelled": "Afbrudt"}
colours = dict(zip(labels.values(), ["green", "red", "#A6B1C4"], strict=True))
counts = Counter(job["status"] for job in jobs)
stages = {
    "Check Unix scripts": "Linux-installation",
    "Run python -m unittest discover -v": "Windows-test",
    "Test chat and browser tools in Chromium": "Browsertest",
    "Check Windows scripts": "Windows-installation",
}
failures = Counter(stages[j["fejltrin"]] for j in jobs if j["status"] == "failure")
print("Job i alt", dict(counts))
print("Fejl pr. trin", dict(failures))
summary = [["Kørsel", *labels.values()]]
matrix = [["Kørsel", "Linux 3.11", "Linux 3.13", "Windows 3.11", "Windows 3.13"]]
links = []
for r in runs:
    group = [j for j in jobs if j["runde"] == r]
    group.sort(key=lambda j: (j["platform"], j["python"]))
    assert len(group) == 4 and len({j["run_id"] for j in group}) == 1
    n = Counter(j["status"] for j in group)
    summary.append([f"Nr. {r}", *(n[k] for k in labels)])
    matrix.append([f"Nr. {r}", *(labels[j["status"]] for j in group)])
    url = (
        "https://github.com/Aksefar/Sovereign-Operator/actions/runs/"
        + group[0]["run_id"]
    )
    links.append(f"[Kørsel {r}]({url})")
    print(summary[-1])

source = {"type": "grafana-testdata-datasource", "uid": "pr2data"}
panels = []


def panel(kind, title, pos, options, rows=None, defaults=None, overrides=None):
    item = {
        "id": len(panels) + 1,
        "type": kind,
        "title": title,
        "gridPos": dict(zip(("x", "y", "w", "h"), pos, strict=True)),
        "options": options,
        "fieldConfig": {"defaults": defaults or {}, "overrides": overrides or []},
    }
    if rows:
        stream = io.StringIO()
        csv.writer(stream, lineterminator="\n").writerows(rows)
        item["datasource"] = source
        item["targets"] = [
            {
                "refId": "A",
                "scenarioId": "csv_content",
                "datasource": source,
                "csvContent": stream.getvalue(),
            }
        ]
    panels.append(item)


def note(title, pos, content):
    panel("text", title, pos, {"mode": "markdown", "content": content})


def colour(value):
    return {"mode": "fixed", "fixedColor": value}


def override(name, **options):
    return {
        "matcher": {"id": "byName", "options": name},
        "properties": [{"id": k, "value": v} for k, v in options.items()],
    }


note(
    "",
    (0, 0, 24, 2),
    "**Sovereign Operator  /  PR #2**　 ·　 GitHub Actions　 ·　 Historisk udsnit　 ·　 "
    "Hver kørsel tester to systemer med to Python-versioner.",
)
for i, (name, value, shade) in enumerate(
    [
        ("Kørsler", len(runs), "light-blue"),
        *((text, counts[key], colours[text]) for key, text in labels.items()),
    ]
):
    panel(
        "stat",
        name if not i else f"Job · {name}",
        (i * 6, 2, 6, 4),
        {
            "reduceOptions": {"calcs": ["lastNotNull"]},
            "graphMode": "none",
            "textMode": "value",
            "colorMode": "value",
        },
        [["Antal"], [value]],
        {"color": colour(shade), "decimals": 0},
    )

panel(
    "barchart",
    "Dashboarding  ·  Hvordan gik de fire kørsler?",
    (0, 6, 12, 9),
    {
        "orientation": "vertical",
        "stacking": "normal",
        "showValue": "auto",
        "barWidth": 0.75,
        "groupWidth": 0.7,
        "fillOpacity": 85,
        "tooltip": {"mode": "multi", "sort": "none"},
        "legend": {
            "calcs": [],
            "displayMode": "list",
            "placement": "bottom",
            "showLegend": True,
        },
    },
    summary,
    {"min": 0, "max": 4, "decimals": 0},
    [override(k, color=colour(v)) for k, v in colours.items()],
)
panel(
    "table",
    "Hvilke job bestod?  ·  Kolonnerne viser Python-versioner",
    (12, 6, 12, 9),
    {"showHeader": True, "cellHeight": "md"},
    matrix,
    {
        "custom": {"align": "center", "cellOptions": {"type": "color-text"}},
        "mappings": [
            {
                "type": "value",
                "options": {
                    k: {"text": k, "color": c, "index": i}
                    for i, (k, c) in enumerate(colours.items())
                },
            }
        ],
    },
    [
        override(
            "Kørsel", **{"custom.width": 82, "custom.cellOptions": {"type": "auto"}}
        )
    ],
)
note(
    "Reporting  ·  Hvad kan vi konkludere?",
    (0, 15, 12, 6),
    "**Sidste kørsel bestod med 4 af 4 job.** De første tre kørsler havde fejl. "
    "Tre job blev afbrudt i første kørsel, så vi kender ikke deres endelige resultat.\n\n"
    "Se de originale kørsler på GitHub　\n\n" + "　 ·　".join(links),
)
note(
    "Data mining  ·  Hvor gentog fejlen sig?",
    (12, 15, 12, 6),
    f"**Browsertesten fejlede {failures['Browsertest']} gange** på Linux med Python 3.13. "
    "I kørsel 2 kunne Playwright ikke installere browseren. I kørsel 3 kunne browserens sandbox ikke starte.\n\n"
    "Samme trin, to årsager. Loggene forklarer forskellen.",
)
dashboard = {
    "title": "Fra første fejl til fire beståede job",
    "uid": "so-ci-pr2",
    "schemaVersion": 41,
    "version": 1,
    "editable": False,
    "timepicker": {"hidden": True},
    "refresh": "",
    "panels": panels,
}
(ROOT / "dashboard/ci.json").write_text(
    json.dumps(dashboard, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
