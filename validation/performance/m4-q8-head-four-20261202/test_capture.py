# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from capture import HERE, score_screen


class CapturedHeadReplay(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.journal = Path(self.tmp.name) / "events.jsonl"
        self.rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))

    def replay(self):
        self.journal.write_text("\n".join(map(json.dumps, self.rows)))
        return score_screen(self.journal)

    def test_missing_or_incorrect_results(self):
        pair = next(row for row in self.rows if row["phase"] == "pair")
        witness = next(row for row in self.rows if row.get("op") == "witness-4")
        for values, key in ((pair["result"]["outputs"][0], 1), (pair["result"]["outputs"][1], 6),
                            (witness["result"], "four_calls")):
            old = values[key]
            values[key] = "0" * 64 if isinstance(old, str) else old - 1
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "wrong operands, routing or outputs"):
                self.replay()
            values[key] = old
        self.rows.remove(pair)
        with self.assertRaisesRegex(ValueError, "missing or out-of-order"):
            self.replay()

    def test_allocations_are_a_gate(self):
        for row in self.rows:
            if row["phase"] == "pair":
                result = row["result"]
                result["allocations"] = [tile for tile in result["tiles"]]
                result["bytes"] = [64 * tile for tile in result["tiles"]]
        result = self.replay()
        self.assertFalse(result["checks"]["allocations"])
        self.assertFalse(result["checks"]["bytes"])
        self.assertFalse(result["passed"])

    def test_each_timed_sweep_must_fit_in_its_interval(self):
        row = next(row for row in self.rows if row["phase"] == "pair")
        row["result"]["ns"][1] += row["end"] - row["begin"]
        with self.assertRaisesRegex(ValueError, "durations exceed"):
            self.replay()
