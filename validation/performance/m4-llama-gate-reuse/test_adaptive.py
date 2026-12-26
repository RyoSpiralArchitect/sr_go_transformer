# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from itertools import permutations
import sys
import unittest
from unittest.mock import patch

# The older study loaders prepend directories with their own test_archive modules.
with patch.object(sys, 'path', sys.path.copy()):
    from adaptive.evaluate import HERE, ORDERS, check_activity, load, score, timing


class AdaptiveStudy(unittest.TestCase):
    def test_schedule(self):
        expected = Counter({"".join(x): 2 for x in permutations("BHS")})
        expected.update(("BB", "HH", "SS"))
        for name in ("forward", "reverse"):
            self.assertEqual(Counter(ORDERS[name][1:]), expected)
        self.assertEqual(ORDERS["reverse"], [s[::-1] for s in ORDERS["forward"]])

    def test_reference_mapping_and_exclusions(self):
        times = {"B": 110, "H": 120, "S": 100}
        panels = {name: [dict(pair=i, sample={"ns": [times[arm] if len(order) == 3 else 1]*7})
                         for i, order in enumerate(ORDERS[name]) if i for arm in order]
                  for name in ("forward", "reverse")}
        result = timing(panels)
        self.assertTrue(result["criteria_met"])
        self.assertEqual(len(result["controls"]), 6)
        for arm in "BHS":
            self.assertEqual(result["arms"][arm]["steps"], 168)
            self.assertEqual(result["arms"][arm]["median_of_medians_ns"], times[arm])
        for ref in "BH":
            metric = result["comparisons"][ref]["metrics"]["maximum"]
            self.assertEqual(metric["ratio"], times["S"]/times[ref])
            self.assertEqual(metric["wins"], 24)

    def test_impossible_transfers(self):
        check_activity([[28, 0, 0]]*7)
        check_activity([[28, 28, 56]]*7)
        for sample in ([28, 1, 3], [28, 2, 1], [27, 1, 1], [28, 0, 1]):
            with self.assertRaisesRegex(ValueError, "invalid handoffs"):
                check_activity([sample]*7)

    def test_archive(self):
        self.assertEqual(score(), load(HERE, "result.json"))
