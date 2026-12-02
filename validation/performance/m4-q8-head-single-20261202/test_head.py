# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import head


class SingleHeadDecision(unittest.TestCase):
    def test_archived_decision(self):
        journal = head.HERE / "events.jsonl"
        screen = head.screen_result(journal)
        self.assertEqual(screen, head.read(head.HERE / "results.json"))
        decision = head.decision(head.HERE / "ordinary", journal)
        self.assertEqual(decision, head.read(head.HERE / "decision.json"))
        if screen["passed"]:
            report = decision["ordinary"]
            self.assertEqual(report["target"]["exact_replays"], 128)
            self.assertEqual(sum(s["exact_replays"] for b in report["blocks"].values()
                                 for s in b["sessions"].values()), 512)
            for name in ("llama-first", "llama-second"):
                sessions = report["blocks"][name]["sessions"]
                self.assertNotIn("control_median", sessions["1"]["checks"])
                self.assertIn("control_median", sessions["2"]["checks"])
            self.assertEqual(decision["adopt"], report["target"]["passed"] and report["controls_and_memory_passed"])
        else:
            self.assertFalse(decision["adopt"])
            self.assertIsNone(decision["ordinary"])
        self.assertEqual(decision["shipped"], screen["selected"] if decision["adopt"] else "A")

    def test_no_screen_winner(self):
        screen = {"passed": False, "selected": "A", "journal_sha256": "f" * 64}
        with TemporaryDirectory() as tmp, patch.object(head, "screen_result", return_value=screen):
            path = Path(tmp) / "ordinary"
            self.assertEqual(head.decision(path, None)["shipped"], "A")
            with self.assertRaisesRegex(ValueError, "did not qualify"):
                head.run({}, None, path, None)
            self.assertFalse(path.exists())
            path.mkdir()
            with self.assertRaisesRegex(ValueError, "exists after failed screen"):
                head.decision(path, None)

    def test_ordinary_target_counts_only_single_session(self):
        samples = [(1, "A", [10, 12]), (2, "A", [20, 22]),
                   (1, "B", [15, 16]), (2, "B", [5, 6]),
                   (1, "A", [11, 13]), (1, "B", [17, 18])]
        rows = [dict(event="decode", wave=0, round=0, sessions=n, label=arm, result={"Ns": values})
                for n, arm, values in samples]
        with TemporaryDirectory() as tmp:
            journal = Path(tmp) / "events.jsonl"
            journal.write_text("\n".join(map(json.dumps, rows)))
            seen = set()
            self.assertEqual(head.single_rounds(journal, 2, seen), [(2, {"A": 46, "B": 66})])
            with self.assertRaisesRegex(ValueError, "reused Llama replay timings"):
                head.single_rounds(journal, 4, seen)

    def test_selected_manifest(self):
        full = head.read(head.HERE / "builds.json")
        for winner in "BC":
            with self.subTest(winner=winner), head.paired_view(winner) as view:
                self.assertEqual(head.read(view / "builds.json"), {"A": full["A"], "B": full[winner]})
                self.assertEqual((view / "protocol.json").read_bytes(), (head.HERE / "protocol.json").read_bytes())
        full["A"]["binary"] = full["C"]["binary"]
        with self.assertRaisesRegex(ValueError, "adopted #101"):
            head.check_arms(full)

    def test_release_data_cannot_be_relabelled(self):
        screen = {"passed": True, "selected": "C", "journal_sha256": "e" * 64}
        with TemporaryDirectory() as tmp, patch.object(head, "screen_result", return_value=screen):
            previous = head.RELEASE / "ordinary"
            path = Path(tmp)
            stamps = [dict(json.loads(row), selected="C", screen=screen["journal_sha256"])
                      for row in (previous / "collection.jsonl").read_bytes().splitlines()]
            (path / "collection.jsonl").write_text("\n".join(map(json.dumps, stamps)))
            for name, _ in head.down.SPEC["order"]:
                (path / (name + ".jsonl")).symlink_to(head.down.journal_path(previous, name))
            with self.assertRaisesRegex(ValueError, "expected start"):
                head.decision(path, None)
