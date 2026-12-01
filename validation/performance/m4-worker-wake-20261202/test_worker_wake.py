# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from score import all_models, score
from trial import HERE, PREVIOUS, SPEC, probe


class WorkerWakeStudy(unittest.TestCase):
    def test_archive_replays(self):
        self.assertEqual(all_models(), json.loads((HERE / "results.json").read_bytes()))

    def test_initial_attempts_have_no_timed_samples(self):
        io = list(map(json.loads, (HERE / "first-llama-incomplete.jsonl").read_bytes().splitlines()))
        memory = list(map(json.loads, (HERE / "llama-memory-stop.jsonl").read_bytes().splitlines()))
        self.assertEqual([r["event"] for r in io], ["start", "ready", "ready"])
        self.assertEqual([r["event"] for r in memory], ["start", "memory_stop"])
        self.assertGreater(memory[-1]["memory"]["swapouts"], memory[0]["memory"]["swapouts"])
        for name in ("first-llama-incomplete", "llama-memory-stop"):
            with self.assertRaises(ValueError):
                score("llama32-3b", HERE / (name + ".jsonl"))

    def test_traces_and_channel_counts(self):
        traces = score("llama32-3b", HERE / "diagnostic.jsonl", True)["traces"]
        published = json.loads((HERE / "traces/summary.json").read_bytes())
        self.assertEqual(set(traces), set(published))
        for key, r in published.items():
            p = HERE / "traces" / (key + ".trace.gz")
            self.assertEqual(probe.sha(p), r["packed_sha256"])
            self.assertEqual(hashlib.sha256(gzip.decompress(p.read_bytes())).hexdigest(), traces[key])
            self.assertEqual(r["raw_sha256"], traces[key])
            self.assertEqual(r["measured_forwards"], 7)
            for field, value in r["totals"].items():
                self.assertEqual(sum(part[field] for part in r["projections"]), value)
            for part in r["projections"]:
                self.assertEqual(part["submitted"], part["acknowledged"])
                self.assertLessEqual(part["worker_wakes"], part["submitted"])
                self.assertLessEqual(part["owner_wakes"], part["acknowledged"])
                expected = (
                    3 if key == "B-1" and part["role"] in ("q", "k", "v", "o", "gate", "up", "down") else 4
                )
                self.assertEqual(part["submitted"], part["calls"] * expected)
            self.assertEqual(r["totals"]["calls"], 7 * (28 * 8 + 1))

    def test_cli_against_previous_release(self):
        prev = json.loads((PREVIOUS / "cli.json").read_bytes())
        out = json.loads((HERE / "cli.json").read_bytes())
        self.assertEqual(prev["builds"]["B"]["sha256"], out["binaries"]["A"])
        self.assertEqual(len(prev["cases"]), len(out["cases"]))
        for c, ref in zip(out["cases"], prev["cases"]):
            self.assertEqual(
                (c["model"], c["revision"], c["flags"]), (ref["model"], ref["revision"], ref["flags"])
            )
            self.assertEqual(c["observed"], ref["outputs"]["A/unset"])

    def test_reject_corrupt_or_incomplete_journals(self):
        raw = (HERE / "gpt2.jsonl").read_bytes()
        with TemporaryDirectory() as directory:
            p = Path(directory) / "events.jsonl"
            for event, keys, value in [
                ("start", ("builds",), "wrong"),
                ("ready", ("result", "executor_bytes"), 1),
                ("decode", ("result", "Signature", "KV"), "0" * 64),
                ("decode", ("label",), "?"),
                ("decode", ("result", "Ns"), [0] * SPEC["steps"]),
            ]:
                with self.subTest(event=event, keys=keys):
                    rows = list(map(json.loads, raw.splitlines()))
                    node = next(r for r in rows if r["event"] == event)
                    for key in keys[:-1]:
                        node = node[key]
                    node[keys[-1]] = value
                    p.write_text("\n".join(map(json.dumps, rows)) + "\n")
                    with self.assertRaises(ValueError):
                        score("gpt2", p)
            p.write_bytes(raw[: raw.rfind(b"\n", 0, -1) + 1])
            with self.assertRaises(ValueError):
                score("gpt2", p)
            p.write_bytes(raw + b"null\n")
            with self.assertRaises(ValueError):
                score("gpt2", p)


if __name__ == "__main__":
    unittest.main()
