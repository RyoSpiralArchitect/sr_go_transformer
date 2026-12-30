# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
import gzip
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.confirm import audit, run, headroom


class DirectHandoff(unittest.TestCase):
    def test_headroom(self):
        samples = [
            dict(
                elapsed_ns=i * 5_000_000_000,
                power=run.panel.collect.settle.AC,
                low_power=0,
                memory=dict(free_percent=60, swapouts=6),
            )
            for i in range(13)
        ]
        self.assertTrue(headroom.ready(samples))
        with patch.dict(samples[3]["memory"], free_percent=59):
            self.assertFalse(headroom.ready(samples))
        with patch.dict(samples[7]["memory"], swapouts=9):
            self.assertFalse(headroom.ready(samples))
        self.assertFalse(headroom.ready(samples[1:]))
        self.assertEqual(audit.stopped()["replays"], 0)

    def test_expired_private_preflight(self):
        private = audit.HERE / "private"
        rows = [json.loads(line) for line in (private / "settle.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 119)
        self.assertTrue(595_000_000_000 <= rows[-1]["elapsed_ns"] < 600_000_000_000)
        self.assertTrue(all(b["elapsed_ns"] > a["elapsed_ns"] for a, b in zip(rows, rows[1:])))
        self.assertTrue(all(r["power"] == run.panel.collect.settle.AC and r["low_power"] == 0 for r in rows))
        self.assertEqual({r["memory"]["swapouts"] for r in rows}, {69776})
        free = [r["memory"]["free_percent"] for r in rows]
        self.assertEqual((min(free), max(free)), (44, 59))
        self.assertFalse(any(headroom.ready(rows[i - 12 : i + 1]) for i in range(12, len(rows))))
        self.assertFalse((private / "journal.jsonl").exists())

    def test_orders(self):
        for cell, n in (("short", 2), ("dual", 2), ("target", 6)):
            first = list(run.schedule(1, cell))
            second = list(run.schedule(2, cell))
            self.assertEqual(second, [(i, "F" if a == "M" else "M") for i, a in first])
            self.assertEqual(first[:2], [(0, "M"), (0, "F")])
            counts = Counter(a + b for (_, a), (_, b) in zip(first[2::2], first[3::2]))
            self.assertEqual(counts["MF"], n)
            self.assertEqual(counts["FM"], n)
            self.assertEqual(counts["MM"], 2 if cell == "target" else 0)
            self.assertEqual(counts["FF"], counts["MM"])
        builds = run.manifests()
        self.assertEqual(
            builds["M"]["sources"]["cmd/monolith/monolith.go"], builds["M"]["diagnostic"]["runtime"]
        )
        self.assertNotEqual(
            builds["F"]["sources"]["cmd/monolith/monolith.go"], builds["F"]["diagnostic"]["runtime"]
        )

    def test_decision(self):
        total = dict(ratio=0.98, wins=18, strata=dict(first=0.99, second=0.97, before=0.97, after=0.99))
        ratios = dict(total=total, cpu=dict(ratio=1.01), maximum=dict(ratio=1.01))
        arms = dict(F=dict(over100=2), M=dict(over100=2))
        cells = {k: dict(ratios=dict(total=dict(ratio=1.05))) for k in ("short", "dual")}
        cells["target"] = dict(arms=arms, ratios=ratios)
        self.assertTrue(audit.decision(cells)["passed"])
        for obj, change in (
            (total, dict(ratio=0.98001)),
            (total, dict(wins=17)),
            (total["strata"], dict(before=1.0)),
            (ratios["cpu"], dict(ratio=1.011)),
            (ratios["maximum"], dict(ratio=1.011)),
            (arms["F"], dict(over100=3)),
            (cells["short"]["ratios"]["total"], dict(ratio=1.051)),
            (cells["dual"]["ratios"]["total"], dict(ratio=1.051)),
        ):
            with patch.dict(obj, change):
                self.assertFalse(audit.decision(cells)["passed"])

    def test_journal(self):
        with gzip.open(audit.HERE / "journal.jsonl.gz") as f:
            rows = list(map(json.loads, f))
        warm = next(r for r in rows if r.get("pair") == 0)
        load = next(r for r in rows if r["event"] == "loaded")
        parent = next(r for r in rows if r["event"] == "verified")
        measured = next(r for r in rows if r.get("pair") == 1 and r["cell"] == "target")
        for obj, change in (
            (load["memory"], dict(swapouts=load["memory"]["swapouts"] + 1)),
            (load, dict(packed_bytes=0)),
            (load, dict(low_power=1)),
            (warm["sample"], dict(signature={})),
            (warm["sample"], dict(Arm="F")),
            (measured["sample"], dict(CPU=[[0, 0]] * 7)),
            (measured["sample"], dict(IO=[[0, -1]] * 7)),
            (measured, dict(arm="X")),
            (parent, dict(parent={})),
        ):
            with patch.dict(obj, change), self.assertRaises(ValueError):
                audit.read(rows)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            audit.read(rows[:-1])
        with self.assertRaisesRegex(ValueError, "trailing"):
            audit.read(rows + rows[-1:])

    def test_replay(self):
        saved = json.loads((audit.HERE / "result.json").read_bytes())
        result = audit.score()
        self.assertEqual(result, saved)
        self.assertEqual(result["environment"]["replays"], 108)
        self.assertEqual(len(result["cells"]["target"]["controls"]), 8)
        for k, r in result["cells"].items():
            for a in "MF":
                self.assertEqual(r["arms"][a]["steps"], 168 if k == "target" else 56)
                for key in ("wall_ns", "cpu_ns", "over100"):
                    self.assertEqual(r["arms"][a][key], sum(v[a][key] for v in r["passes"].values()))
