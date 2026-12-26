# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from itertools import permutations
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

with patch.object(sys, "path", sys.path.copy()):
    from workers.analyze import HERE, PANELS, comparison, load, read, samples, score, stability, stats, validate
    from workers.plot import render
    from workers.worker_panel import check, AC, BATTERY


class WorkersTest(unittest.TestCase):
    def test_worker_is_not_slot(self):
        # Same worker is last in every layer, moving through the four slots.
        layers = [[[(i+j)%4, 10, 12, 14 if (i+j)%4 == 3 else 13] for i in range(4)] for j in range(28)]
        span = dict(Worker=[[28, 280, 336, last] for last in (0,0,0,28)])
        s = stats([(100, dict(Layers=layers, Gate=span, Other=span))])
        self.assertEqual(s["worker_last"], [0,0,0,28])
        self.assertEqual(s["range_last"], [7]*4)
        self.assertEqual((s["same_worker"], s["same_range"], s["concentrated"]), (27,0,1))
        self.assertEqual(stats([]), dict(steps=0))

    def test_reject_bad_identity(self):
        rows, _ = read(HERE, "trace")
        n,t = samples(rows["first"])[0]
        t["Layers"][0][1][0] = 4
        with self.assertRaisesRegex(ValueError,"invalid worker"):
            validate(t,n)

    def test_orders_and_scoring(self):
        times = dict(B=110,E=115,U=100)
        groups = {}
        for name, plan in PANELS["trial"].items():
            expected = Counter({"".join(x):2 for x in permutations("BEU")})
            expected.update(("BB","EE","UU"))
            self.assertEqual(Counter(plan[1:]),expected)
            groups[name] = [dict(pair=i,sample=dict(ns=[times[a] if len(order)==3 else 1]*7))
                            for i,order in enumerate(plan) if i for a in order]
        out = comparison(groups)
        self.assertTrue(out["advance"])
        for ref in "BE":
            self.assertEqual(out["comparisons"][ref]["metrics"]["maximum"]["ratio"],100/times[ref])
        self.assertEqual(out["arms"]["U"]["steps"],168)
        self.assertEqual(len(out["controls"]),6)

    def test_reject_power_transition(self):
        m = dict(free_percent=41,swapouts=2)
        for source,other in ((AC,BATTERY),(BATTERY,AC)):
            row = dict(power=source,low_power=0,memory=m)
            check(row, m, source)
            with self.assertRaisesRegex(ValueError,"power"):
                check(row, m, other)
            with self.assertRaises(ValueError):
                check(row, dict(m,swapouts=1), source)

    def test_stability(self):
        rows = [dict(offset=i, power=AC, mode=0) for i in range(31)]
        self.assertEqual(stability(rows, AC), 30)
        with self.assertRaisesRegex(ValueError, "short"):
            stability(rows[1:], AC)
        rows[1]["power"] = BATTERY
        with self.assertRaisesRegex(ValueError, "unstable"):
            stability(rows, AC)

    def test_svg(self):
        svg = render(HERE)
        ET.fromstring(svg)
        self.assertEqual(svg,(HERE/"workers.svg").read_text())

    def test_replay(self):
        self.assertEqual(score(),load(HERE,"result.json"))
