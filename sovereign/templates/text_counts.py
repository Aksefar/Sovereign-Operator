"""Case-insensitive word frequency demo. Run with python -I text_counts.py."""

import json
import re
import timeit
import unittest
from collections import Counter


def counts(text):
    return Counter(re.findall(r"[^\W\d_]+", text.casefold()))


sample = "Map, measure, map. Straße STRASSE 42"


class WordTests(unittest.TestCase):
    def test_unicode(self):
        self.assertEqual(counts(sample), {"map": 2, "measure": 1, "strasse": 2})

    def test_no_words(self):
        self.assertEqual(counts("_ 123"), {})


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    print(
        json.dumps(
            dict(
                tests=result.testsRun,
                example=counts(sample),
                repetitions=1000,
                seconds=timeit.timeit(lambda: counts(sample), number=1000),
            )
        )
    )
