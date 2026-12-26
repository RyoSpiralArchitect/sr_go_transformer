# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
import copy
import gzip
from itertools import permutations
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.row import build, panel, report


class PendingRows(unittest.TestCase):
    def test_schedule(self):
        for cell, count in (("short", 20), ("target", 60), ("dual", 20)):
            orders = []
            for batch in (1, 2):
                rows = list(panel.schedule(batch, cell))
                self.assertEqual(len(rows), count)
                self.assertEqual(Counter(a for k, _, a in rows if k == "warm"), dict.fromkeys("FRBD", 1))
                for i in range(1, 13 if cell == "target" else 5):
                    order = tuple(a for k, j, a in rows if k == "mixed" and j == i)
                    self.assertEqual(sorted(order), sorted("FRBD"))
                    orders.append(order)
            if cell == "target":
                self.assertCountEqual(orders, permutations("FRBD"))

    def test_stop(self):
        stopped = report.interrupted()
        self.assertEqual(stopped["verified_before_stop"], 34)
        self.assertTrue(stopped["last_match"])
        self.assertEqual(stopped["stopped"]["swapouts"] - stopped["before"], 3512)
        with gzip.open(report.HERE / "interrupted/journal.jsonl.gz", "rt") as source:
            rows = list(map(json.loads, source))
        initial = panel.stable(report.HERE / "interrupted")
        with self.assertRaises(ValueError):
            report.read(rows, initial)
        rows[-1]["memory"]["swapouts"] = initial["swapouts"]
        with self.assertRaises(ValueError):
            report.read(rows, initial, stopped=True)

    def test_evidence(self):
        with gzip.open(report.HERE / "interrupted/journal.jsonl.gz", "rt") as source:
            rows = [
                r for r in map(json.loads, source) if r.get("cell") == "target" and r.get("kind") == "warm"
            ]
        self.assertEqual([r["arm"] for r in rows], list("FRBD"))
        _, want = panel.previous.fixture("target")
        for r in rows:
            arm, s = r["arm"], r["sample"]
            panel.verify(s, arm, "target", want)
            self.assertEqual(s["StagedBytes"], build.SCRATCH[arm])
            for key, bad in [
                ("StagedBytes", s["StagedBytes"] + 2),
                ("Arm", "?"),
                ("Trace", []),
                ("Calls", [113] * 6 + [114]),
                ("signature", dict(want, kv="drift")),
                ("CPU", []),
                ("ns", [1] * 6 + [0]),
            ]:
                with self.subTest(arm=arm, key=key), self.assertRaises(ValueError):
                    panel.verify(dict(s, **{key: bad}), arm, "target", want)
            with self.assertRaises(ValueError):
                panel.verify(s, arm, "short", want)

    def test_selection(self):
        def metric():
            return dict(ratio=1, wins=12, strata=dict.fromkeys(("first", "second", "before", "after"), 1))

        controls = dict(comparisons={a + "F": metric() for a in "RBD"})
        target = dict(
            arms={a: dict(staged_bytes=b, over100=0) for a, b in build.SCRATCH.items()},
            comparisons={
                a + "F": {k: metric() for k in ("total", "typical", "cpu", "maximum")} for a in "RBD"
            },
        )
        cells = dict(target=target, short=controls, dual=copy.deepcopy(controls))
        target["comparisons"]["RF"]["total"]["ratio"] = 0.98
        target["comparisons"]["DF"]["total"]["ratio"] = 0.999
        self.assertEqual(report.decision(cells)["preferred"], "D")
        target["comparisons"]["DF"]["total"]["strata"]["before"] = 1.031
        self.assertEqual(report.decision(cells)["preferred"], "B")
        controls["comparisons"]["BF"]["ratio"] = 1.051
        self.assertEqual(report.decision(cells)["preferred"], "R")
        self.assertFalse(report.decision(cells)["arms"]["R"]["speed"]["passed"])
        target["comparisons"]["RF"]["cpu"]["ratio"] = 1.021
        self.assertIsNone(report.decision(cells)["preferred"])


if __name__ == "__main__":
    unittest.main()
