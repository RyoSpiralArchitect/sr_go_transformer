# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import attention_witness as witness


class AttentionWitnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.journal = Path(self.tmp.name) / "witness.jsonl"
        ready = {"executor_bytes": 120}
        warm = {n: {"decode": {"IDs": [n]}} for n in (1, 2)}
        arms = {arm: {"binary": arm} for arm in "AB"}
        for context in (patch.object(witness, "pinned", return_value=("builds", arms)),
                        patch.object(witness.prior.parent, "golden", return_value=(None, ready, warm))):
            context.start()
            self.addCleanup(context.stop)
        self.rows = [dict(event="start", builds="builds")]
        for arm in "AB":
            for n in (1, 2):
                sites = {}
                for i, (name, single) in enumerate((("q", 150528), ("k", 50176), ("v", 50176), ("o", 150528))):
                    sites[name] = dict(boundaries=196, inputs=("f" if i < 3 else "e") * 64,
                                       outputs=str(i) * 64, single_calls=single if n == 1 else 0,
                                       pair_calls=2 * single if (arm, n) == ("A", 2) else 0,
                                       four_calls=single if (arm, n) == ("B", 2) else 0)
                self.rows.append(dict(event="forward", arm=arm, sessions=n, binary=arm, ready=ready,
                                      warm=warm[n], witness=dict(signature=copy.deepcopy(warm[n]["decode"]), sites=sites)))
            self.rows.append(dict(event="exit", arm=arm, code=0))

    def score(self):
        self.journal.write_text("\n".join(map(json.dumps, self.rows)))
        return witness.verify(self.journal)

    def test_positive_routes(self):
        self.assertTrue(self.score()["passed"])

    def test_projection_bits_and_native_calls(self):
        changes = (("A", 1, "q", "single_calls"), ("B", 2, "q", "pair_calls"),
                   ("A", 2, "k", "four_calls"), ("B", 2, "v", "four_calls"),
                   ("B", 2, "o", "boundaries"), ("B", 1, "k", "inputs"),
                   ("B", 2, "v", "outputs"), ("B", 2, "o", "inputs"), ("B", 2, "o", "outputs"))
        for arm, n, name, field in changes:
            with self.subTest(case=(arm, n, name, field)):
                row = next(r for r in self.rows if r.get("arm") == arm and r.get("sessions") == n)
                site = row["witness"]["sites"][name]
                value = site[field]
                site[field] = "d" * 64 if isinstance(value, str) else value + 1
                with self.assertRaises(ValueError):
                    self.score()
                site[field] = value

    def test_shared_inputs_even_if_arms_agree(self):
        for row in self.rows:
            if row.get("sessions") == 2:
                row["witness"]["sites"]["v"]["inputs"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "Q/K/V inputs"):
            self.score()

    def test_full_decode_signature(self):
        self.rows[1]["witness"]["signature"]["IDs"] = []
        with self.assertRaisesRegex(ValueError, "full decode signature"):
            self.score()
