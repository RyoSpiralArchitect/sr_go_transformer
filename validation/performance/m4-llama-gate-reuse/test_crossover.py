# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from itertools import permutations
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from crossover.analyze import HERE, SETS, decode, load, report, schedule, score, split


class CrossoverTest(unittest.TestCase):
    def rows(self):
        return list(map(json.loads, (HERE/"ac.jsonl").read_bytes().splitlines()))

    def test_orders(self):
        for launch in SETS:
            orders = schedule(launch)
            self.assertEqual(launch, orders[0])
            self.assertCountEqual([s for s in orders[1:] if len(s) == 3],
                                  ["".join(p) for p in permutations(launch)])
            self.assertCountEqual([s for s in orders if len(s) == 2], ["BB", "DD"])
        for half in (SETS[:2], SETS[2:]):
            self.assertCountEqual([s[0] for s in half], ["B", "D"])
            self.assertCountEqual([s[1] for s in half], ["H", "S"])

    def test_accounting(self):
        span = dict(Calls=28, Jobs=112, Start=10, CPU=80, Residual=5, Join=5, AllCPU=300)
        trace = dict(Gate=span, Other=span)
        got = split(225, trace)
        self.assertEqual(got["Outside"], 25)
        self.assertEqual(got["AllCPU"], 600)
        with self.assertRaisesRegex(ValueError, "overlap"):
            split(199, trace)

    def test_guards(self):
        for field, value in (("power", "Battery"), ("low_power", 1), ("memory", dict(free_percent=29, swapouts=0)),
                             ("offset", 0), ("arm", "D")):
            rows = self.rows()
            rows[2][field] = value
            with self.assertRaises(ValueError):
                decode(rows)
        with self.assertRaises(ValueError):
            decode(self.rows()[:-1])

    def test_tracking_required(self):
        rows = self.rows()
        for row in rows:
            if row["event"] == "decode":
                row["sample"]["ns"] = [2_000_000_000 if row["launch"] in SETS[2:] else 1_000_000_000]*7
        out = report(rows)
        self.assertTrue(out["broad"] and out["tracking"])
        self.assertEqual(out["contributors"], ["Outside"])
        for r in rows:
            if r.get("arm") == "D":
                r["sample"]["ns"] = [1_000_000_000]*7
        out = report(rows)
        self.assertTrue(out["broad"])
        self.assertFalse(out["tracking"])
        self.assertEqual(out["contributors"], [])

    def test_archive(self):
        result = score()
        self.assertEqual(result, load(HERE, "result.json"))
        self.assertEqual(result["replay_count"], 100)
        self.assertEqual(len(result["controls"]), 8)
        for half in result["halves"]:
            self.assertEqual([half[a]["n"] for a in "BHSD"], [84, 42, 42, 84])
