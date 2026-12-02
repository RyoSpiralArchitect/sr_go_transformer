# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from attention import HERE, RELEASE, check_arms, down, score


class AttentionStudy(unittest.TestCase):
    def test_ordinary_decision(self):
        report = score(HERE / "ordinary", HERE / "attention-witness.jsonl")
        self.assertEqual(report, json.loads((HERE / "ordinary/results.json").read_bytes()))
        self.assertEqual(report["target"]["exact_replays"], 128)
        self.assertEqual(len(report["target"]["wave_ratios"]), 4)
        self.assertEqual(report["adopt"], report["target"]["passed"] and report["controls_and_memory_passed"])

    def test_reject_another_witness(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            ledger = (HERE / "ordinary/collection.jsonl").read_text().splitlines()
            ledger[0] = json.dumps(dict(json.loads(ledger[0]), witness="0" * 64))
            (work / "collection.jsonl").write_text("\n".join(ledger))
            with self.assertRaisesRegex(ValueError, "another attention witness"):
                score(work, HERE / "attention-witness.jsonl")

    def test_reject_relabelled_ffn_trials(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            witness = HERE / "attention-witness.jsonl"
            # Even binding the prior timings to today's witness must fail the event-header check.
            signature = json.loads((HERE / "ordinary/collection.jsonl").read_text().splitlines()[0])["witness"]
            old = RELEASE / "ordinary"
            ledger = [dict(json.loads(row), witness=signature) for row in (old / "collection.jsonl").read_text().splitlines()]
            (work / "collection.jsonl").write_text("\n".join(map(json.dumps, ledger)))
            for block, _ in down.SPEC["order"]:
                (work / (block + ".jsonl")).symlink_to(down.journal_path(old, block))
            with self.assertRaisesRegex(ValueError, "expected start"):
                score(work, witness)

    def test_reject_changed_release_binary(self):
        manifest = json.loads((HERE / "builds.json").read_bytes())
        manifest["A"]["binary"] = manifest["B"]["binary"]
        with self.assertRaisesRegex(ValueError, "baseline differs"):
            check_arms(manifest)
