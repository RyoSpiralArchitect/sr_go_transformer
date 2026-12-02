# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from assess_real import assess
from experiment import HERE


class RealDownReplay(unittest.TestCase):
    def test_committed_result(self):
        score = assess(HERE / "events.jsonl")
        self.assertEqual(score, json.loads((HERE / "results.json").read_bytes()))
        self.assertEqual(score["target"]["pairs"], 24)
        self.assertEqual([p["pairs"] for p in score["by_process"]], [12, 12])
        self.assertEqual([p["pairs"] for p in score["by_first_width"].values()], [12, 12])
        self.assertEqual([c["pairs"] for c in score["same_width_second_over_first"].values()], [4, 4])
        self.assertEqual((score["boundaries_per_sweep"], score["calls_per_native_witness"]), (196, 301056))

    def test_reject_cross_process_or_nonidentical_data(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            mutations = [
                ("pair", lambda r: r["result"].update(pid=r["pid"] + 1)),
                ("pair", lambda r: r["result"].update(widths=[16, 16])),
                ("pair", lambda r: r["result"].update(ns=[r["end"] - r["begin"], 1])),
                ("pair", lambda r: r["result"]["outputs"].__setitem__(1, "f" * 64)),
                ("capture", lambda r: r["result"].update(inputs="a" * 64)),
                ("witness", lambda r: r["result"].update(calls=0)),
                ("seal", lambda r: r["result"]["weights"][4].update(Scales="b" * 64)),
            ]
            for kind, mutate in mutations:
                with self.subTest(kind=kind, mutation=mutate):
                    rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
                    mutate(next(r for r in rows if r["event"] == kind))
                    path.write_text("\n".join(map(json.dumps, rows)))
                    with self.assertRaises(ValueError):
                        assess(path)

    def test_reject_incomplete_or_extra_collection(self):
        source = (HERE / "events.jsonl").read_bytes()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            for altered in (source.rsplit(b"\n", 2)[0], source + b"false\n"):
                path.write_bytes(altered)
                with self.assertRaises(ValueError):
                    assess(path)

    def test_detect_duplicate_with_reversed_order(self):
        rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
        forward = next(r for r in rows if r["event"] == "pair" and r["order"] == "8/16")
        reverse = next(r for r in rows if r["event"] == "pair" and r["order"] == "16/8" and r["process"] == 1)
        # Small legal durations isolate the width-aligned duplicate check from the wall-clock check.
        forward["result"]["ns"] = [101, 103]
        reverse["result"]["ns"] = [103, 101]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            path.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaisesRegex(ValueError, "reused width-aligned timings"):
                assess(path)

    def test_include_before_pair_memory_in_minimum(self):
        rows = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
        next(r for r in rows if r["event"] == "before_pair")["memory"]["free_percent"] = 30
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            path.write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(assess(path)["minimum_free_percent"], 30)
