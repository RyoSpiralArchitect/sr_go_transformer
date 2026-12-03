# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import screen


class HeadWidenScreen(unittest.TestCase):
    def test_schedule(self):
        for run in (0, 1):
            pairs = [op for phase, op in screen.schedule(run) if phase == "pair"]
            self.assertEqual(len(pairs), 24)
            for mixed in screen.CONTRASTS:
                self.assertEqual((pairs.count(mixed), pairs.count(mixed[::-1])), (3, 3))
            for arm in screen.MODES:
                self.assertEqual(pairs.count(arm*2), 2)

    def test_leaf_and_operand_proof(self):
        outputs = screen.Outputs()
        for arm, leaf_calls in (("A", 64128), ("C", 32064), ("D", 32064)):
            counts = [0, 0, 0]
            counts[screen.MODES.index(arm)] = 7 * leaf_calls
            witness = dict(arm=arm, pid=9, counts=counts, outputs=outputs.outputs)
            outputs.check("witness", "witness-" + arm, 9, witness)
            with self.assertRaises(ValueError):
                outputs.check("witness", "witness-" + arm, 9, dict(witness, counts=[0, 0, 0]))
        weights = dict(outputs.weights)
        weights["weight_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            outputs.check("seal", "seal-real", 9, dict(pid=9, boundaries=7, inputs=outputs.inputs,
                          outputs=outputs.outputs, **weights))

    def test_archived_screen(self):
        path = screen.HERE / "screen.jsonl"
        result = screen.score(path)
        self.assertEqual(result, screen.read(screen.HERE / "screen-results.json"))
        self.assertEqual(result["evaluated_projections"], 672)
        with TemporaryDirectory() as folder:
            dest = Path(folder) / "truncated.jsonl"
            dest.write_bytes(b"\n".join(path.read_bytes().splitlines()[:-1]))
            with self.assertRaises(ValueError):
                screen.score(dest)
