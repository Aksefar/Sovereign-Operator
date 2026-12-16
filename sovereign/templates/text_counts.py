"""Case-insensitive word frequencies in the supplied evidence. Run with python -I text_counts.py."""

import json
import re
import timeit
import unittest
from collections import Counter
from pathlib import Path


def counts(text):
    return Counter(re.findall(r"[^\W\d_]+", text.casefold()))


source = Path("input.txt").read_text(encoding="utf-8")


class WordTests(unittest.TestCase):
    def test_totals(self):
        self.assertEqual(
            sum(counts(source).values()),
            len(re.findall(r"[^\W\d_]+", source.casefold())),
        )

    def test_case(self):
        self.assertEqual(counts(source), counts(source.casefold()))


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    print(
        json.dumps(
            dict(
                tests=result.testsRun,
                result=counts(source),
                repetitions=1000,
                seconds=timeit.timeit(lambda: counts(source), number=1000),
            )
        )
    )
