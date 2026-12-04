# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import itertools
import json
from fractions import Fraction
from pathlib import Path
import shutil
import tempfile
import unittest

from replay import collect, ratio_summary, score

ARCHIVE = Path(__file__).resolve().parent


class ResidentTimingTest(unittest.TestCase):
    def test_orders_cover_all_factor_combinations(self):
        observed = {
            (block["launch"][0], block["measure"][0], block["tile"][0])
            for block in collect.blocks()
        }
        expected = set(itertools.product(("A0", "C"), ("A0", "C"), ("control-tile", "post")))
        self.assertEqual(observed, expected)

    def test_threshold_is_strict(self):
        threshold = Fraction(105, 100)
        self.assertFalse(ratio_summary([threshold])["median_over_105"])
        self.assertTrue(ratio_summary([threshold + Fraction(1, 10**9)])["median_over_105"])

    def test_decision_matches_archive(self):
        self.assertEqual(score(ARCHIVE), json.loads((ARCHIVE / "result.json").read_bytes()))

    def test_parity_and_missing_samples_fail(self):
        rows = [json.loads(line) for line in (ARCHIVE / "trials.jsonl").read_bytes().splitlines()]
        timed = next(i for i, row in enumerate(rows) if row["event"] == "timed")
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for name in ("A.json", "C.json"):
                shutil.copyfile(ARCHIVE / name, folder / name)
            journal = folder / "trials.jsonl"
            corrupted = dict(rows[timed], reply=dict(rows[timed]["reply"], signature={}))
            for edited in (
                rows[:timed] + rows[timed+1:],
                rows[:timed] + [corrupted] + rows[timed+1:],
            ):
                journal.write_text("\n".join(map(json.dumps, edited)) + "\n")
                with self.assertRaises(ValueError):
                    score(folder)
