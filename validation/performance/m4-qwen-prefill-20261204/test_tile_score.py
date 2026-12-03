# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import tempfile
import unittest

import tile_score as t

ARCHIVE = Path(__file__).resolve().parent / "tile"


class TileReplayTest(unittest.TestCase):
    def test_diagnosis_matches_published_result(self):
        actual = t.score("diagnosis", ARCHIVE, ARCHIVE)
        self.assertTrue(actual["passed"])
        self.assertEqual(actual, json.loads((ARCHIVE / "diagnosis-result.json").read_bytes()))

    def test_paired_journal_matches_published_decision(self):
        result = t.score("pairs", ARCHIVE, ARCHIVE)
        self.assertEqual(result, json.loads((ARCHIVE / "pairs-result.json").read_bytes()))
        self.assertTrue(result["exact"] and result["memory_passed"])
        self.assertTrue(all(c["tile"]["passed"] for c in result["cells"].values()))
        self.assertFalse(any(c["decode"]["passed"] for c in result["cells"].values()))

    def test_changed_decode_logit_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            for name in ("diagnosis.jsonl", "attempt1"):
                (archive / name).symlink_to(ARCHIVE / name)
            rows = list(map(json.loads, (ARCHIVE / "pairs.jsonl").read_bytes().splitlines()))
            row = next(r for r in rows if r["event"] == "timed" and r["sessions"] == 2 and r["arm"] == "B")
            row["reply"]["decode"]["signature"]["logits"][1] = "0" * 64
            (archive / "pairs.jsonl").write_text("\n".join(map(json.dumps, rows)))
            result = t.score("pairs", archive, ARCHIVE)
            self.assertFalse(result["exact"])
            self.assertFalse(result["passed"])

    def test_interrupted_attempt_contains_warmups_only(self):
        result = t.score("diagnosis", ARCHIVE, ARCHIVE)
        self.assertGreater(t.interrupted_end(ARCHIVE, ARCHIVE, result["end_ns"]), result["end_ns"])

    def test_tile_and_decode_boundaries_use_exact_ratios(self):
        def groups(a, b):
            return [[{"tile_ns": n, "decode": {"ns": [n]}} for n in
                     (a if arm == "A" else b for arm in order)] for order in t.tile.ORDERS]
        for key, percent in [("tile", 98), ("decode", 105)]:
            for extra, passed in [(0, True), (1, False)]:
                with self.subTest(key=key, extra=extra):
                    self.assertEqual(t.comparison(groups(10**20, percent*10**18 + extra), key)["passed"], passed)

    def test_tile_needs_three_wins_even_when_median_passes(self):
        replay = lambda ns: {"tile_ns": ns}
        pairs = [[replay(100), replay(100)] for _ in t.tile.ORDERS]
        pairs[0][1] = replay(70)
        pairs[1][0] = replay(80)
        summary = t.comparison(pairs, "tile")
        self.assertLess(summary["median_ratio"], 0.98)
        self.assertEqual(summary["wins"], 2)
        self.assertFalse(summary["passed"])

    def test_truncated_journal_and_stage_count_fail(self):
        source = (ARCHIVE / "diagnosis.jsonl").read_bytes().splitlines()
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            journal = archive / "diagnosis.jsonl"
            journal.write_bytes(b"\n".join(source[:-1]))
            with self.assertRaisesRegex(ValueError, "incomplete journal"):
                t.score("diagnosis", archive, ARCHIVE)
            rows = list(map(json.loads, source))
            timed = next(row for row in rows if row["event"] == "diagnostic")
            timed["reply"]["stages"]["attention"]["calls"] -= 1
            journal.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaisesRegex(ValueError, "stage count"):
                t.score("diagnosis", archive, ARCHIVE)

    def test_aliasing_or_incorrect_tile_changes_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            rows = list(map(json.loads, (ARCHIVE / "diagnosis.jsonl").read_bytes().splitlines()))
            for row in rows:
                if row["event"] in ("warm", "diagnostic"):
                    row["reply"]["kv_sha256"] = "0"*64
            (archive / "diagnosis.jsonl").write_text("\n".join(map(json.dumps, rows)))
            result = t.score("diagnosis", archive, ARCHIVE)
            self.assertFalse(result["exact"])
            self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
