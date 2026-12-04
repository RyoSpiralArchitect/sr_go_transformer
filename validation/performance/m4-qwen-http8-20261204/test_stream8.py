# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from release import decide
from replay import assess, score_phase, timings
import stream8

HERE = Path(__file__).resolve().parent


class EightTokenTest(unittest.TestCase):
    def test_release_decision_replays(self):
        self.assertEqual(decide(), json.loads((HERE / "decision.json").read_bytes()))

    def test_exact_boundaries_and_token_index(self):
        samples = timings({"begin": 9, "token_ns": [10, 20, 30, 41, 51, 61, 71, 82]})
        self.assertEqual(samples["tokens_2_to_4"], 31)
        self.assertEqual(samples["first_to_eighth"], 72)
        self.assertEqual(samples["gap_to_8"], 11)
        for boundary in (Fraction(98, 100), Fraction(105, 100)):
            with self.subTest(boundary=boundary):
                pair = {"A":[{"window": 100}], "B":[{"window": int(boundary * 100)}]}
                self.assertTrue(assess([pair], "window", "slowest", boundary)["passed"])
                pair["B"][0]["window"] += 1
                self.assertFalse(assess([pair], "window", "slowest", boundary)["passed"])

    def test_frame_timestamps_exclude_heartbeats_and_terminal_event(self):
        archive = json.loads((HERE / "long" / "result.json").read_bytes())
        output = archive["outputs"]["8:0"]
        frames = [b": keep-alive\n\n"]
        for token in output["tokens"]:
            frames.append(b"event: token\ndata: " + json.dumps(token).encode() + b"\n\n")
        frames.append(b"event: done\ndata: " + json.dumps(output["done"]).encode() + b"\n\n")
        clock = iter(range(1, 11)).__next__
        response = stream8.read_stream(BytesIO(b"".join(frames)), 8, 0, clock)
        self.assertEqual(response["token_ns"], list(range(1, 9)))
        self.assertEqual(response["end"], 10)
        self.assertEqual(response["heartbeats"], 1)

    def test_missing_sample_and_altered_completion_fail(self):
        base = HERE / "long"
        rows = [json.loads(line) for line in (base / "http.jsonl").read_bytes().splitlines()]
        i = next(j for j, row in enumerate(rows) if row["event"] == "timed")
        response = rows[i]["responses"][0]
        corrupted = dict(rows[i], responses=[dict(response, done=dict(response["done"], completion_tokens=7)),
                                              *rows[i]["responses"][1:]])
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            shutil.copyfile(base / "freeze.json", folder / "freeze.json")
            for changed in (rows[:i] + rows[i + 1:], rows[:i] + [corrupted] + rows[i + 1:]):
                (folder / "http.jsonl").write_text("\n".join(map(json.dumps, changed)) + "\n")
                with self.assertRaises(ValueError):
                    score_phase(folder, "long")
