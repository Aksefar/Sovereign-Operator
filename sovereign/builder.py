"""Run only repository-owned, scripts on submitted evidence in a disposable directory."""

import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .policy import autopilot

FILES = {"csv": "csv_audit.py", "text": "text_counts.py"}


@autopilot
def build(cfg, key, lead):
    project = lead["project"]
    name = FILES[project]
    parent = cfg.home / "proof"
    parent.mkdir(exist_ok=True)
    target = parent / key
    if parent.resolve() != parent or target.is_symlink():
        raise ValueError("Invalid proof directory")
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        folder = Path(tmp) / "artifact"
        folder.mkdir()
        (folder / name).write_bytes(
            (Path(__file__).parent / "templates" / name).read_bytes()
        )
        if project == "csv":
            with (folder / "input.csv").open(
                "w", encoding="utf-8", newline=""
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow(["key", "title", "evidence", "step"])
                writer.writerow([key, lead["title"], lead["evidence"], lead["step"]])
        else:
            (folder / "input.txt").write_text(lead["evidence"], encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", name],
            cwd=folder,
            env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=True,
        )
        result = json.loads(proc.stdout)
        if result["tests"] < 2:
            raise RuntimeError("Proof tests did not run")
        result["python"] = sys.version.split()[0]
        (folder / "results.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
        if target.exists():
            # A crash may leave an earlier proof. Never execute it or trust its result.
            for path in folder.iterdir():
                old = target / path.name
                if old.is_symlink() or not old.is_file() or old.stat().st_size > 262144:
                    raise ValueError("Invalid cached proof")
                if path.name == "results.json":
                    previous = json.loads(old.read_bytes())
                    if any(
                        previous[k] != result[k]
                        for k in ("tests", "result", "repetitions")
                    ):
                        raise ValueError("Proof mismatch")
                elif old.read_bytes() != path.read_bytes():
                    raise ValueError("Proof inputs changed")
        else:
            folder.rename(target)
    return str(target.relative_to(cfg.home))


@autopilot
def review_proof(cfg, proof, project, ask):
    results = json.loads(
        (cfg.home / proof / "results.json").read_text(encoding="utf-8")
    )
    return ask(
        "coding",
        "Suggest one missing edge-case test for this Python evidence check. Return prose only.",
        dict(
            project=FILES[project],
            tests=results["tests"],
            repetitions=results["repetitions"],
        ),
        depth=2,
    )
