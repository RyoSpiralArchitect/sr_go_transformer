# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import head


class Q8HeadDecision(unittest.TestCase):
    def test_archived_decision(self):
        journal = head.HERE / "events.jsonl"
        _, screen = head.screen_result(journal)
        self.assertEqual(screen, json.loads((head.HERE / "results.json").read_bytes()))
        outcome = head.decision(head.HERE / "ordinary", journal)
        self.assertEqual(outcome, json.loads((head.HERE / "decision.json").read_bytes()))
        if screen["passed"]:
            ordinary = outcome["ordinary"]
            self.assertEqual(ordinary["target"]["exact_replays"], 128)
            self.assertEqual(sum(c["exact_replays"] for b in ordinary["blocks"].values()
                                 for c in b["sessions"].values()), 512)
            self.assertEqual(outcome["adopt"], ordinary["target"]["passed"] and ordinary["controls_and_memory_passed"])
        else:
            self.assertIsNone(outcome["ordinary"])
            self.assertFalse(outcome["adopt"])

    def test_failed_screen_closes_ordinary_collection(self):
        screen = dict(passed=False, journal_sha256="a" * 64)
        with TemporaryDirectory() as temp, patch.object(head, "screen_result", return_value=({}, screen)):
            path = Path(temp) / "ordinary"
            self.assertFalse(head.decision(path, None)["adopt"])
            with self.assertRaisesRegex(ValueError, "screen did not pass"):
                head.run({}, None, path, None)
            self.assertFalse(path.exists())
            path.mkdir()
            with self.assertRaisesRegex(ValueError, "exists after failed"):
                head.decision(path, None)

    def test_reject_relabelled_release_measurements(self):
        with TemporaryDirectory() as temp:
            work, previous = Path(temp), head.RELEASE / "ordinary"
            stamp = "f" * 64
            # Relabel the previous ordinary journals with a passing screen.
            # The event headers must still carry the new ordinary protocol and binaries.
            records = [dict(json.loads(line), screen=stamp)
                       for line in (previous / "collection.jsonl").read_bytes().splitlines()]
            (work / "collection.jsonl").write_text("\n".join(map(json.dumps, records)))
            for name, _ in head.down.SPEC["order"]:
                (work / (name + ".jsonl")).symlink_to(head.down.journal_path(previous, name))
            pins = json.loads((head.HERE / "pins.json").read_bytes())
            with patch.object(head, "screen_result", return_value=(pins, dict(passed=True, journal_sha256=stamp))):
                with self.assertRaisesRegex(ValueError, "expected start"):
                    head.decision(work, None)

    def test_reject_wrong_baseline(self):
        manifest = json.loads((head.HERE / "builds.json").read_bytes())
        manifest["A"]["binary"] = manifest["B"]["binary"]
        with self.assertRaisesRegex(ValueError, "adopted #100"):
            head.check_arms(manifest)
