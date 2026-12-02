# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from capture import CONTRASTS, HERE, ORDERS, choose, score_screen


class ThreeHeadScreen(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Path(tmp.name) / "events.jsonl"
        self.rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))

    def replay(self):
        self.journal.write_text("\n".join(map(json.dumps, self.rows)))
        return score_screen(self.journal)

    def test_incomplete_or_mismatched_comparisons(self):
        first = next(row for row in self.rows if row["phase"] == "pair")
        witness = next(row for row in self.rows if row.get("op") == "witness-B")
        for values, index, replacement in ((first["result"]["outputs"][0], 6, "0"*64),
                                           (witness["result"]["counts"], 1, 0)):
            old = values[index]
            values[index] = replacement
            with self.assertRaisesRegex(ValueError, "wrong operands, routing or outputs"):
                self.replay()
            values[index] = old
        again = next(row for row in self.rows if row.get("op") == "BB" and row["phase"] == "pair")
        self.rows.remove(again)
        with self.assertRaisesRegex(ValueError, "missing or out-of-order"):
            self.replay()

    def test_gate_rejects_extra_allocations(self):
        for row in self.rows:
            if row["phase"] == "pair":
                v = row["result"]
                for key in ("bytes", "allocations"):
                    v[key] = [2 if mode == "A" else 3 for mode in v["order"]]
        result = self.replay()
        for name in ("AB", "AC"):
            self.assertFalse(result["comparisons"][name]["checks"]["allocations"])
            self.assertFalse(result["comparisons"][name]["checks"]["bytes"])
        self.assertEqual(result["selected"], "A")
        self.assertFalse(result["passed"])

    def test_selection_and_order(self):
        for ab, ac, bc, expected in ((False, False, True, "A"), (True, False, True, "B"),
                                     (False, True, False, "C"), (True, True, False, "B"),
                                     (True, True, True, "C")):
            decisions = {key: {"passed": v} for key, v in zip(CONTRASTS, (ab, ac, bc))}
            self.assertEqual(choose(decisions), expected)
        for run in ORDERS:
            for pair in CONTRASTS:
                self.assertEqual((run.count(pair), run.count(pair[::-1])), (3, 3))
            for pair in ("AA", "BB", "CC"):
                self.assertEqual(run.count(pair), 2)

    def test_impossible_duration(self):
        row = next(row for row in self.rows if row["phase"] == "pair")
        row["result"]["ns"][0] = row["end"] - row["begin"]
        with self.assertRaisesRegex(ValueError, "durations exceed"):
            self.replay()
