# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from short_score import HERE, journal, measured, replay, reproduced, score

ARCHIVE = HERE / "short"


class HistoricalShortControl(unittest.TestCase):
    def test_published_investigation_replays(self):
        self.assertEqual(score(ARCHIVE), json.loads((ARCHIVE/"result.json").read_bytes()))

    def test_three_excesses_and_controls(self):
        high = Fraction(110,100)
        limit = Fraction(105,100)
        self.assertTrue(reproduced([high,high,high,1],[Fraction(2,100),Fraction(3,100)]))
        self.assertFalse(reproduced([high,high,limit,limit],[0,0]))
        self.assertFalse(reproduced([high]*4,[Fraction(1,10),0]))

    def test_stage_leaf_contamination_is_rejected(self):
        rows = journal(ARCHIVE/"diagnostic.jsonl")
        row = next(r for r in rows if r["event"]=="timed")
        row["metrics1"]["short_probe_seven_calls"] += 1
        with TemporaryDirectory() as tmp:
            broken = Path(tmp)/"corrupt.jsonl"
            broken.write_text("\n".join(map(json.dumps,rows)))
            builds=json.loads((ARCHIVE/"diagnostic-builds.json").read_bytes())
            with self.assertRaisesRegex(ValueError,"dispatch"):
                replay(broken,"diagnostic",builds)

    def test_torn_metric_window(self):
        row = next(r for r in journal(ARCHIVE/"ordinary.jsonl") if r["event"]=="timed")
        row["metrics1"]["batch_compute"][0] += 1
        with self.assertRaisesRegex(ValueError,"sample count"):
            measured(row)
