# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from replay import Stream, route_matches, score, summarize
from bench import HERE, ORDERS, arms_for, schedule


def paired(reference, candidate, second_noise):
    result = []
    for order in ORDERS:
        values = [reference if arm == "A" else candidate for arm in order]
        if order in ("AA", "BB"):
            values = [1000, second_noise]
        result.append([dict(ns=[t] * 7, bytes=0, allocations=0, workspace_bytes=4) for t in values])
    return result


class QwenDecodeReplay(unittest.TestCase):
    def test_exact_inclusive_limits_and_strict_noise(self):
        self.assertTrue(summarize(paired(100, 103, 1000), 128)["passed"])
        self.assertFalse(summarize(paired(100, 104, 1000), 128)["passed"])
        self.assertTrue(summarize(paired(100, 102, 1000), 1024)["passed"])
        self.assertTrue(summarize(paired(100, 98, 1019), 4096)["passed"])
        self.assertFalse(summarize(paired(100, 98, 1020), 4096)["passed"])
        self.assertFalse(summarize(paired(100, 99, 1000), 4096)["passed"])

    def test_schedule_and_witness(self):
        ordinary = list(schedule("ordinary"))
        for sessions in (1, 2):
            for prefix in (128, 1024, 4096):
                events = [(e, a) for e, a, f in ordinary
                          if f["sessions"] == sessions and f["prefix"] == prefix]
                self.assertEqual(events[:4], [("prepare", "A"), ("prepare", "B"), ("warm", "A"), ("warm", "B")])
                self.assertEqual("".join(a for e, a in events[4:] if e == "timed"), "".join(ORDERS))
        self.assertEqual(arms_for("stage-B"), "B")
        r = dict(attention_calls=168, shared_calls=168, per_head_calls=0, three_calls=672, four_calls=672)
        self.assertTrue(route_matches(r, "B", 2, 4096))
        self.assertFalse(route_matches(r, "B", 2, 128))
        self.assertFalse(route_matches(r, "A", 2, 4096))
        self.assertFalse(route_matches({**r, "four_calls": 0}, "B", 2, 4096))

    def test_truncation_and_order(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            row = dict(event="start", time_ns=1, memory={"free_percent": 80, "swapouts": 4})
            path.write_text(json.dumps(row) + "\n")
            with self.assertRaisesRegex(ValueError, "unexpected"):
                Stream(path).take("complete")
            reader = Stream(path)
            reader.take("start")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                reader.take("ready")

    def test_phase_order_uses_previous_completion_time(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            memory = {"free_percent": 80, "swapouts": 4}
            path.write_text(json.dumps(dict(event="start", time_ns=20, memory=memory)) + "\n")
            for previous_end in (20, 21):
                with self.subTest(previous_end=previous_end), self.assertRaises(ValueError):
                    Stream(path, previous_end).take("start")
            Stream(path, previous_end=19).take("start")

    def test_published_archive(self):
        actual = score(HERE, HERE)
        self.assertEqual(actual, json.loads((HERE / "results.json").read_bytes()))
        decision = json.loads((HERE / "decision.json").read_bytes())
        self.assertEqual(decision, dict(passed=actual["passed"], shipped=actual["selected"]))


if __name__ == "__main__":
    unittest.main()
