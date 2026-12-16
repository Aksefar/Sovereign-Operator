"""Audit the exported input record. Run with python -I csv_audit.py."""

import csv
import io
import json
import timeit
import unittest
from pathlib import Path


def audit(text):
    rows = csv.reader(io.StringIO(text))
    header = next(rows, [])
    seen = set()
    counts = dict(records=0, duplicates=0, incomplete=0)
    for row in rows:
        counts["records"] += 1
        if not row or len(row) != len(header) or not all(cell.strip() for cell in row):
            counts["incomplete"] += 1
        elif row[0] in seen:
            counts["duplicates"] += 1
        else:
            seen.add(row[0])
    return counts


source = Path("input.csv").read_text(encoding="utf-8")


class AuditTests(unittest.TestCase):
    def test_quality(self):
        result = audit(source)
        self.assertGreater(result["records"], 0)
        self.assertEqual(result["incomplete"], 0)
        self.assertEqual(result["duplicates"], 0)

    def test_empty(self):
        self.assertEqual(audit("")["records"], 0)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    print(
        json.dumps(
            dict(
                tests=result.testsRun,
                result=audit(source),
                repetitions=1000,
                seconds=timeit.timeit(lambda: audit(source), number=1000),
            )
        )
    )
