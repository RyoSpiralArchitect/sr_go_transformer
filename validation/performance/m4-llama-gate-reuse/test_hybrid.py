# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from itertools import permutations
import unittest

from hybrid.replay import HERE, SETS, load, score, summarize


def synthetic(hybrid):
    rows = []
    base = [50_000_000]*6 + [100_000_000]
    for name, orders in SETS.items():
        for order in orders[1:]:
            if len(order) == 3:
                rows.append((name, order, {"H": hybrid(name, order), "B": base, "C": base}))
    return summarize(rows, [])


class HybridPanel(unittest.TestCase):
    def test_balance(self):
        for orders in SETS.values():
            expected = Counter({"".join(order): 2 for order in permutations("BCH")})
            expected.update(("BB", "CC", "HH"))
            self.assertEqual(Counter(orders[1:]), expected)

    def test_cutoffs(self):
        def at_limit(*_):
            return [50_500_000]*6 + [98_000_000]
        self.assertTrue(synthetic(at_limit)["advance"])
        self.assertFalse(synthetic(lambda *_: [50_500_001]*6 + [98_000_000])["advance"])
        self.assertFalse(synthetic(lambda *_: [50_000_000]*6 + [98_000_001])["advance"])

    def test_bad_order_and_rare_spike(self):
        def bad_order(name, order):
            peak = 100 if order.index("H") < order.index("B") else 90
            return [50_000_000]*6 + [peak*1_000_000]
        result = synthetic(bad_order)
        self.assertFalse(result["comparisons"]["B"]["metrics"]["maximum"]["passed"])
        result = synthetic(lambda name, order: [50_000_000]*6 +
                           [100_000_001 if name == "forward" and order == "HBC" else 96_000_000])
        self.assertTrue(result["comparisons"]["B"]["metrics"]["maximum"]["passed"])
        self.assertFalse(result["advance"])

    def test_archive(self):
        self.assertEqual(score(), load(HERE, "result.json"))

    def test_power_change_rejected(self):
        from hybrid.replay import panel, validated_rows
        for name in SETS:
            self.assertEqual(len(validated_rows(HERE / "first-attempt", name)), 45)
        with self.assertRaisesRegex(ValueError, "power changed"):
            panel(HERE / "first-attempt", "reverse")

    def test_single_stratum_cannot_carry_maximum(self):
        def bad_second_set(name, order):
            peak = 100 if name == "reverse" and order in ("BCH", "CHB", "HBC", "HCB") else 94
            return [50_000_000]*6 + [peak*1_000_000]
        m = synthetic(bad_second_set)["comparisons"]["B"]["metrics"]["maximum"]
        self.assertEqual(m["wins"], 16)
        self.assertLess(m["ratio"], .98)
        self.assertEqual(m["strata"]["reverse"], 1)
        self.assertFalse(m["passed"])
