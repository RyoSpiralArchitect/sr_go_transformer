# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compact import HERE, PREVIOUS, decision, score_ordinary, score_screen


class CompactDown(unittest.TestCase):
    def test_archived_screen(self):
        report = score_screen(HERE / "events.jsonl")
        self.assertEqual(report, json.loads((HERE / "results.json").read_bytes()))
        self.assertEqual(report["evaluated_projections"], 12544)
        self.assertEqual(report["target"]["pairs"], 24)

    def test_reject_prior_screen_and_larger_executor(self):
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            score_screen(PREVIOUS / "events.jsonl")
        rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
        ready = next(row["result"] for row in rows if row["phase"] == "ready")
        self.assertEqual(ready["executor_bytes"], 120)
        ready["executor_bytes"] = 128
        with TemporaryDirectory() as folder:
            journal = Path(folder) / "events.jsonl"
            journal.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaisesRegex(ValueError, "identity"):
                score_screen(journal)

    def test_ordinary_gate(self):
        screen = HERE / "events.jsonl"
        folder = HERE / "ordinary"
        if not score_screen(screen)["passed"]:
            self.assertFalse(folder.exists(), "ordinary trials require a passing screen")
            return
        report = score_ordinary(folder, screen)
        self.assertEqual(report, json.loads((folder / "results.json").read_bytes()))
        self.assertEqual(report["target"]["exact_replays"], 128)
        self.assertEqual(len(report["target"]["wave_ratios"]), 4)
        self.assertEqual(report["passed"], report["target"]["passed"] and report["controls_and_memory_passed"])
        verdict = decision(folder, screen, HERE / "ffn-witness.jsonl")
        self.assertEqual(verdict, json.loads((HERE / "decision.json").read_bytes()))
        self.assertEqual(verdict["adopt"], report["passed"])
        with TemporaryDirectory() as temp:
            working = Path(temp)
            stamps = list(map(json.loads, (folder / "collection.jsonl").read_bytes().splitlines()))
            stamps[0]["screen"] = "0" * 64
            (working / "collection.jsonl").write_text("\n".join(map(json.dumps, stamps)))
            with self.assertRaisesRegex(ValueError, "different projection screen"):
                score_ordinary(working, screen)
