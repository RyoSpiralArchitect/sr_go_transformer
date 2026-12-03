# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from score import HERE, round_summary, score, verdict


class FirstWaveOrder(unittest.TestCase):
    def test_archived_result(self):
        result = score(HERE / "events.jsonl")
        self.assertEqual(result, json.loads((HERE / "results.json").read_bytes()))
        self.assertEqual((result["exact_replays"], result["processes"]), (128, 8))
        self.assertEqual([(p["original_block"], p["reversed_block"]) for p in result["pairs"]],
                         [(0, 1), (3, 2)])

    def test_tampered_journal(self):
        original = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
        processes = {row["arm"]: row["pid"] for row in original
                     if row["event"] == "ready" and row["block"] == 1}
        with TemporaryDirectory() as tmp:
            journal = Path(tmp) / "events.jsonl"
            for change in ("truncated", "wrong slot", "wrong process"):
                with self.subTest(change=change):
                    rows = original.copy()
                    if change == "truncated":
                        rows.pop()
                    else:
                        i = next(i for i, row in enumerate(rows)
                                 if row["event"] == "decode" and row["block"] == 1)
                        row = rows[i].copy()
                        if change == "wrong slot":
                            row["label"] = row["label"].swapcase()
                        else:
                            row["pid"] = next(pid for arm, pid in processes.items() if arm != row["arm"])
                        rows[i] = row
                    journal.write_text("\n".join(map(json.dumps, rows)))
                    with self.assertRaises(ValueError):
                        score(journal)

    def test_round_sums_both_repeats(self):
        slots = [{"arm": arm, "repeats_ns": ns} for arm, ns in
                 (("A", [150, 50]), ("A", [50, 50]), ("C", [300, 40]), ("C", [40, 40]))]
        result = round_summary(slots)
        self.assertEqual(result["total_ns"], {"A": 300, "C": 420})
        self.assertEqual(result["c_over_a"], 1.4)

    def test_order_diagnostic(self):
        def block(wave, first=1.2, second=1.2):
            return {"median_c_over_a": wave, "hotspots": [{"ratio": first}, {"ratio": second}]}

        cases = [
            ([block(1.1), block(.9), block(.9), block(1.1)], "delay_followed_measurement_slots"),
            ([block(1), block(1.1), block(.9), block(.95)], "initial_delay_not_reproduced"),
            ([block(1.1), block(.9), block(1.0), block(1.1)], "inconclusive"),
            ([block(1.1), block(.9), block(.9, second=1.05), block(1.1)], "inconclusive"),
        ]
        for blocks, expected in cases:
            with self.subTest(expected=expected, blocks=blocks):
                self.assertEqual(verdict(blocks, 1.05)[0], expected)
