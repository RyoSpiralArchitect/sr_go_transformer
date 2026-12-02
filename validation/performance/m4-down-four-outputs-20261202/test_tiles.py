# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from assess_tiles import HERE, assess


class DownTiles(unittest.TestCase):
    def test_published_comparison(self):
        report = assess(HERE / "events.jsonl")
        self.assertEqual(report, json.loads((HERE / "results.json").read_bytes()))
        self.assertEqual(report["target"]["pairs"], 24)
        self.assertEqual([p["pairs"] for p in report["by_process"]], [12, 12])
        self.assertEqual([p["pairs"] for p in report["same_tile_second_over_first"].values()], [4, 4])
        self.assertEqual(report["evaluated_projections"], 12544)

    def test_wrong_route_output_weight_and_order(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            for phase, field in [("witness", "four_calls"), ("pair", "outputs"), ("capture", "weights"),
                                 ("pair", "pid"), ("pair", "tiles")]:
                with self.subTest(phase=phase, field=field):
                    rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
                    next(r["result"] for r in rows if r["phase"] == phase)[field] = -1
                    path.write_text("\n".join(map(json.dumps, rows)))
                    with self.assertRaises(ValueError):
                        assess(path)

    def test_matching_durations_are_valid_but_reused_requests_are_not(self):
        source = (HERE / "events.jsonl").read_bytes()
        rows = list(map(json.loads, source.splitlines()))
        a = next(r for r in rows if r["phase"] == "pair" and r["op"] == "2/4" and r["run"] == 0)
        b = next(r for r in rows if r["phase"] == "pair" and r["op"] == "4/2" and r["run"] == 1)
        a["result"]["ns"], b["result"]["ns"] = [29, 37], [37, 29]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            path.write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(assess(path)["target"]["pairs"], 24)
            b["result"]["sequence"] -= 1
            path.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaisesRegex(ValueError, "missing native sweep"):
                assess(path)
            b["result"]["sequence"] += 1
            b["begin"] = a["begin"]
            path.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaisesRegex(ValueError, "request interval"):
                assess(path)
            path.write_bytes(source.rsplit(b"\n", 2)[0])
            with self.assertRaisesRegex(ValueError, "missing"):
                assess(path)
