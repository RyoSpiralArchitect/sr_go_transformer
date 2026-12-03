# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ordinary_gate as gate


class OrdinaryGate(unittest.TestCase):
    def test_archived_decision(self):
        journal = gate.HERE / "screen.jsonl"
        screen = gate.qualified(journal)
        self.assertEqual(screen, gate.head.read(gate.HERE / "screen-results.json"))
        result = gate.decision(gate.HERE / "ordinary", journal)
        self.assertEqual(result, gate.head.read(gate.HERE / "decision.json"))
        if screen["passed"]:
            report = result["ordinary"]
            self.assertEqual(report["target"]["exact_replays"], 128)
            self.assertEqual(sum(case["exact_replays"] for block in report["blocks"].values()
                                 for case in block["sessions"].values()), 512)
            self.assertEqual(result["adopt"], report["target"]["passed"] and report["controls_and_memory_passed"])
        else:
            self.assertIsNone(result["ordinary"])
            self.assertFalse(result["adopt"])
        self.assertEqual(result["shipped"], "D" if result["adopt"] else "A")

    def test_failed_projection_keeps_release(self):
        failed = dict(passed=False, selected="A", journal_sha256="a" * 64)
        with TemporaryDirectory() as root, patch.object(gate, "qualified", return_value=failed):
            out = Path(root) / "ordinary"
            self.assertEqual(gate.decision(out, None)["shipped"], "A")
            with self.assertRaisesRegex(ValueError, "did not qualify"):
                gate.run({}, None, out, None)
            self.assertFalse(out.exists())
            out.mkdir()
            with self.assertRaisesRegex(ValueError, "exists after a failed screen"):
                gate.decision(out, None)

    def test_ordinary_b_must_be_new_candidate(self):
        prior = gate.head.read(gate.PRIOR / "builds.json")
        ref = gate.head.read(gate.HERE / "protocol.json")["revisions"]
        manifest = {"A": dict(prior["A"], revision=ref["A"]), "B": dict(prior["C"])}
        with self.assertRaisesRegex(ValueError, "B must be candidate D"):
            gate.check_builds(manifest)
        manifest["B"]["revision"] = ref["D"]
        with self.assertRaisesRegex(ValueError, "distinct ordinary executable"):
            gate.check_builds(manifest)
