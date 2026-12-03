# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import unittest

from http_gate import HERE, pairs, score


class HTTPGate(unittest.TestCase):
    def test_balanced_schedule(self):
        first, second = pairs(0), pairs(1)
        self.assertEqual(second, [(o[::-1], s) for o, s in reversed(first)])
        for wave in (first, second):
            self.assertEqual(Counter(o for o, _ in wave), {"AB": 4, "BA": 4, "AA": 2, "BB": 2})
            for order in ("AB", "BA", "AA", "BB"):
                counts = Counter(s for o, s in wave if o == order)
                self.assertEqual(counts[1], counts[29])

    def test_archived_gate(self):
        journal = HERE / "http.jsonl"
        result = score(journal)
        self.assertEqual(result, json.loads((HERE / "http-score.json").read_bytes()))
        samples = [row for row in map(json.loads, journal.read_bytes().splitlines()) if row["event"] == "timed"]
        self.assertEqual(len(samples), 48)
        ratios = []
        for a, b in zip(samples[::2], samples[1::2]):
            if a["arm"] != b["arm"]:
                by_arm = {x["arm"]: x["end"] - x["begin"] for x in (a, b)}
                ratios.append(Fraction(by_arm["B"], by_arm["A"]))
        self.assertEqual(len(ratios), result["mixed_pairs"])
        self.assertEqual(float(median(ratios)), result["median_ratio"])
        self.assertEqual(sum(r < 1 for r in ratios), result["wins"])

    def test_modified_response_or_incomplete_run_rejected(self):
        rows = list(map(json.loads, (HERE / "http.jsonl").read_bytes().splitlines()))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            for failure in ("body", "order", "unfinished"):
                with self.subTest(failure=failure):
                    changed = list(rows)
                    if failure == "unfinished":
                        changed.pop()
                    else:
                        i = next(i for i, row in enumerate(rows) if row["event"] == "timed")
                        changed[i] = dict(changed[i])
                        if failure == "body":
                            changed[i]["body"] += " "
                        else:
                            changed[i]["arm"] = "B" if changed[i]["arm"] == "A" else "A"
                    path.write_text("\n".join(map(json.dumps, changed)))
                    with self.assertRaises(ValueError):
                        score(path)
