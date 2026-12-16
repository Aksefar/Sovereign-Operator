"""Private test data. All inputs are written to the caller's temporary directory."""

import json
from pathlib import Path


def inputs(root, directory):
    path = Path(directory) / "config.toml"
    content = (
        (root / "config.toml")
        .read_text()
        .replace(
            "goals = []",
            """[[goals]]
name="test-a"
kind="income"
keywords=["data"]
[[goals]]
name="test-b"
kind="portfolio"
keywords=["text"]
""",
        )
    )
    path.write_text(content)
    rows = []
    for i, (gross, probability, points, minutes) in enumerate(
        [(120, 0.3, 2, 90), (0, 0, 4, 60), (75, 0.2, 1, 75)]
    ):
        portfolio = i == 1
        rows.append(
            dict(
                kind="portfolio" if portfolio else "income",
                title="text frequency" if portfolio else f"data {i}",
                evidence=f"test evidence {i}",
                step=f"step {i}",
                payoff=gross,
                chance=probability,
                points=points,
                minutes=minutes,
                project="text" if portfolio else "csv",
                actions=["shortlist", "stage", "publish" if portfolio else "message"],
            )
        )
    (path.parent / "opportunities.json").write_text(json.dumps(rows))
    return str(path)
