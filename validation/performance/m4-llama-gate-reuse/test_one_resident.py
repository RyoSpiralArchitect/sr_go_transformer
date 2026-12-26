# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import gzip
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.confirm.solo import sequence, results


class ProcessPairs(unittest.TestCase):
    def test_orders(self):
        expected = "MF FM FM MF FM MF MF FM".split()
        tasks = list(sequence.schedule())
        self.assertEqual(len(tasks), 16)
        for i, order in enumerate(expected):
            self.assertEqual(
                tasks[2 * i : 2 * i + 2], [dict(batch=1 + i // 4, pair=i + 1, arm=a) for a in order]
            )
        self.assertEqual(sequence.panel.cells(1), ("short", "target", "dual"))
        self.assertEqual(sequence.panel.cells(2), ("dual", "target", "short"))

    def test_process_medians(self):
        # The outlier must still contribute to the step counts and aggregate cost.
        def sample(t):
            return dict(ns=[t] * 7, CPU=[[t, 0]] * 7, allocations=1, bytes=2)

        groups = []
        for m in sequence.schedule():
            t = 98 if m["arm"] == "F" else 100
            groups.append([sample(t - 1), sample(t), sample(120_000_000)])
        result = results.summarize(groups)
        self.assertEqual(result["ratios"]["total"]["ratio"], 0.98)
        self.assertEqual(result["ratios"]["cpu"]["wins"], 8)
        self.assertEqual(result["arms"]["F"]["over100"], 56)
        self.assertEqual(result["arms"]["M"]["steps"], 168)
        cells = {k: result for k in ("short", "dual", "target")}
        self.assertTrue(results.decision(cells)["passed"])
        for attr, change in (
            (result["ratios"]["total"], dict(ratio=0.981)),
            (result["ratios"]["total"], dict(wins=5)),
            (result["ratios"]["total"]["strata"], dict(after=1)),
            (result["ratios"]["maximum"], dict(ratio=1.011)),
            (result["ratios"]["cpu"], dict(ratio=1.011)),
            (result["arms"]["F"], dict(over100=57)),
        ):
            with patch.dict(attr, change):
                self.assertFalse(results.decision(cells)["passed"])

    def test_guarded_archive(self):
        with gzip.open(sequence.HERE / "journal.jsonl.gz") as f:
            rows = list(map(json.loads, f))
        initial = sequence.preflight(sequence.HERE)
        with self.assertRaisesRegex(ValueError, "load pressure"):
            results.read(rows, initial)
        groups, env = results.read(rows, initial, allow_stop=True)
        self.assertEqual(env["blocked_before_launch"], dict(batch=2, pair=5, arm="F"))
        with self.assertRaisesRegex(ValueError, "incomplete comparison"):
            results.summarize(groups["target"])
        with self.assertRaisesRegex(ValueError, "trailing records"):
            results.read(rows + rows[-1:], initial, allow_stop=True)
        sample = next(r for r in rows if r["event"] == "sample")
        load = next(r for r in rows if r["event"] == "load")
        stop = next(r for r in rows if r["event"] == "stopped")
        for obj, change in (
            (load["memory"], dict(free_percent=42)),
            (load["memory"], dict(swapouts=initial["swapouts"] + 1)),
            (load, dict(binary="other")),
            (load, dict(arm="F")),
            (sample["sample"], dict(signature={})),
            (sample, dict(index=1)),
            (stop, dict(event="loaded")),
            (stop, dict(low_power=1)),
        ):
            with patch.dict(obj, change), self.assertRaises(ValueError):
                results.read(rows, initial, allow_stop=True)
        with self.assertRaises(ValueError):
            results.read(rows[:-1], initial, allow_stop=True)

    def test_score(self):
        score = results.score()
        self.assertEqual(score, json.loads((sequence.HERE / "result.json").read_text()))
        self.assertIsNone(score["screen"])
        self.assertEqual(score["environment"]["replays"], 64)
        self.assertNotIn("ratios", score["cells"]["target"])
        self.assertEqual(len(score["cells"]["target"]["pairs"]), 4)
        self.assertEqual(score["cells"]["short"]["arms"]["M"]["steps"], 28)
