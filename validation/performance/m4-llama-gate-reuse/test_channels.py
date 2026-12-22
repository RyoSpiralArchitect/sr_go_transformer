# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from itertools import permutations
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.channels import notify


class ChannelControls(unittest.TestCase):
    def test_schedule(self):
        for mode in "GT":
            orders, plans = [], []
            for n in "12":
                rows = list(notify.schedule(mode + n))
                self.assertEqual(len(rows), 60)
                self.assertEqual(
                    Counter(a for k, _, a, _ in rows if k == "control"), dict.fromkeys(notify.ARMS, 2)
                )
                self.assertEqual(
                    Counter(a for k, _, a, _ in rows if k == "warm"), dict.fromkeys(notify.ARMS, 1)
                )
                for i in range(1, 13):
                    group = [(a, key) for k, g, a, key in rows if k == "mixed" and g == i]
                    self.assertEqual(len(set(key for a, key in group)), 1)
                    orders.append(tuple(a for a, key in group))
                    plans.append(group[0][1])
                for col in zip(*orders[-12:]):
                    self.assertEqual(Counter(col), dict.fromkeys(notify.ARMS, 3))
            self.assertCountEqual(orders, permutations(notify.ARMS))
            self.assertCountEqual(plans, range(24) if mode == "G" else ["I"] * 24)
            if mode == "G":
                self.assertEqual(Counter(map(notify.rotation, plans)), dict.fromkeys(range(4), 6))

    @staticmethod
    def fixture():
        jobs = [[i, i, 1, 64, i * 10, i * 10 + 8, i * 10 + 5, i * 10 + 99] for i in range(4)]
        step = dict(Jobs=[jobs] * 28, Joined=[150] * 28)
        return dict(
            Arm="D",
            Rotation=0,
            signature=notify.panel.SIG,
            ns=[5000] * 7,
            allocations=0,
            bytes=0,
            workspace_bytes=4096,
            Trace=[step] * 7,
        )

    def test_send_boundaries(self):
        s = self.fixture()
        notify.validate("G", "D", "I", s)
        with self.assertRaisesRegex(ValueError, "clocks"):
            notify.validate("T", "D", "I", s)
        with self.assertRaisesRegex(ValueError, "executor"):
            notify.validate("G", "S", "I", s)
        for index, bad, err in [
            (0, 2, "work"),
            (1, 0, "owner"),
            (2, 0, "receive"),
            (3, 63, "work"),
            (4, 1, "timeline"),
            (5, 21, "timeline"),
            (6, 9, "timeline"),
            (7, 151, "timeline"),
        ]:
            s = self.fixture()
            s["Trace"][0]["Jobs"][0][1][index] = bad
            with self.assertRaisesRegex(ValueError, err):
                notify.validate("G", "D", "I", s)
