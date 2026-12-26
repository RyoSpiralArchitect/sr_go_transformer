# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
import gzip
from itertools import permutations
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention import panel, report
    from order.residency import score, restart


class HandoffTest(unittest.TestCase):
    def test_orders(self):
        for cell in panel.CELLS:
            orders = []
            for batch in (1, 2):
                rows = list(panel.schedule(batch, cell))
                main = [(i, a) for k, i, a in rows if k == "mixed"]
                for i in sorted(set(i for i, _ in main)):
                    orders.append(tuple(a for p, a in main if p == i))
                self.assertEqual(Counter(a for k, _, a in rows if k == "warm"), dict.fromkeys("MACF", 1))
            if cell == "target":
                self.assertCountEqual(orders, permutations("MACF"))
            else:
                self.assertEqual(len(orders), 8)
                for col in zip(*orders):
                    self.assertEqual(Counter(col), dict.fromkeys("MACF", 2))
                for a, b in permutations("MACF", 2):
                    self.assertEqual(sum(r.index(a) < r.index(b) for r in orders), 4)

    def test_phase_count_and_fallback(self):
        for cell in panel.CELLS:
            _, sig = panel.fixture(cell)
            target = cell == "target"
            s = dict(
                Arm="F",
                signature=sig,
                CPU=[[100, 10]] * 7,
                ns=[300] * 7,
                bytes=1000,
                allocations=11,
                workspace_bytes=64,
                StagedBytes=131072 if target else 0,
                Calls=[113 if target else 225] * 7,
            )
            panel.verify(s, "F", cell, sig)
            with patch.dict(s, Calls=[141] * 7):
                with self.assertRaisesRegex(ValueError, "dispatch"):
                    panel.verify(s, "F", cell, sig)
            with patch.dict(s, StagedBytes=0 if target else 131072):
                with self.assertRaisesRegex(ValueError, "scratch|page"):
                    panel.verify(s, "F", cell, sig)
            with patch.dict(s, signature={}):
                with self.assertRaisesRegex(ValueError, "output"):
                    panel.verify(s, "F", cell, sig)

    def test_pause(self):
        rows = [
            dict(
                elapsed_ns=i * 5_000_000_000,
                power=score.collect.settle.AC,
                low_power=0,
                memory=dict(free_percent=50, swapouts=13),
            )
            for i in range(13)
        ]
        self.assertTrue(restart.ready(rows))
        for changed in (dict(free_percent=49), dict(swapouts=14)):
            with patch.dict(rows[5]["memory"], changed):
                self.assertFalse(restart.ready(rows))
        with patch.dict(rows[5], low_power=1):
            self.assertFalse(restart.ready(rows))
        self.assertFalse(restart.ready(rows[:-1]))

    def test_replay_guards(self):
        with gzip.open(panel.HERE / "journal.jsonl.gz") as journal:
            rows = list(map(json.loads, journal))
        warm = next(r for r in rows if r.get("kind") == "warm")
        ready = next(r for r in rows if r["event"] == "ready")
        control = next(r for r in rows if r.get("kind") == "control")
        for r, mutation in [
            (warm["sample"], dict(signature={})),
            (ready, dict(loaded={})),
            (control, dict(pair=-1)),
            (rows[3], dict(low_power=1)),
        ]:
            with patch.dict(r, mutation):
                with self.assertRaises(ValueError):
                    report.read(rows)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            report.read(rows[:-1])

    def test_archive(self):
        r = report.score()
        self.assertEqual(r, json.loads((panel.HERE / "result.json").read_bytes()))
        self.assertEqual(r["environment"]["replays"], 200)
        for cell, v in r["cells"].items():
            self.assertEqual(v["staged_bytes"], 131072 if cell == "target" else 0)
            for a in panel.ARMS:
                self.assertEqual(v["arms"][a]["steps"], 168 if cell == "target" else 56)
                self.assertEqual(list(v["passes"]), ["T1", "T2"])
                for metric in ("steps", "over100", "wall_ns", "cpu_ns"):
                    self.assertEqual(sum(p[a][metric] for p in v["passes"].values()), v["arms"][a][metric])
        for a, s in r["runtime"]["arms"].items():
            self.assertEqual(s["jobs"], 14 * 4 * panel.COUNTS[a])
            self.assertEqual(s["wakes"], sum(s["by_pass"]))
            self.assertLessEqual(s["wakes"], s["jobs"])
