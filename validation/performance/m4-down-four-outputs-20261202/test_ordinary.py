# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from measure_tiles import probe
from ordinary import HERE, replay


class OrdinaryGate(unittest.TestCase):
    def test_published_gate(self):
        report = replay(HERE / "ordinary")
        self.assertEqual(report, json.loads((HERE / "ordinary" / "results.json").read_bytes()))
        self.assertEqual(report["target"]["exact_replays"], 128)
        self.assertEqual(len(report["target"]["wave_ratios"]), 4)
        self.assertEqual(list(report["blocks"]), ["llama-first", "qwen", "llama-second", "gpt2"])
        self.assertEqual(report["passed"], report["target"]["passed"] and report["controls_and_memory_passed"])

    def test_block_order_and_binary_identity(self):
        original = HERE / "ordinary"
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            for name in ("llama-first", "qwen", "llama-second", "gpt2"):
                (folder / (name + ".jsonl")).symlink_to(original / (name + ".jsonl"))
            stamps = list(map(json.loads, (original / "collection.jsonl").read_bytes().splitlines()))
            stamps[1]["begin"] = stamps[0]["end"]
            stamp = folder / "collection.jsonl"
            stamp.write_text("\n".join(map(json.dumps, stamps)))
            with self.assertRaisesRegex(ValueError, "block sequence"):
                replay(folder)
            rows = list(map(json.loads, (original / "llama-first.jsonl").read_bytes().splitlines()))
            rows[0]["builds"] = "0" * 64
            changed = folder / "llama-first.jsonl"
            changed.unlink()
            changed.write_text("\n".join(map(json.dumps, rows)))
            stamps[0]["sha256"] = probe.sha(changed)
            stamp.write_text("\n".join(map(json.dumps, stamps)))
            with self.assertRaisesRegex(ValueError, "expected start"):
                replay(folder)
