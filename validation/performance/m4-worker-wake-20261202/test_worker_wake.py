# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from barrier import ARCHIVE, collect, design, journal_path, replay
from score import all_models, score
from trial import HERE, PREVIOUS, SPEC, probe


class WorkerWakeStudy(unittest.TestCase):
    def test_archive_replays(self):
        self.assertEqual(all_models(), json.loads((HERE / "results.json").read_bytes()))

    def test_shared_barrier_archive(self):
        spec = design()
        self.assertEqual(replay(ARCHIVE), json.loads((ARCHIVE / "results.json").read_bytes()))
        reference = json.loads((HERE / "builds.json").read_bytes())["A"]
        builds = json.loads((ARCHIVE / "builds.json").read_bytes())
        self.assertEqual(builds["A"]["sources"], reference["sources"])
        self.assertEqual(builds["A"]["binary"], reference["binary"])
        self.assertEqual(spec["reference"], builds["B"]["base"])
        sources_a, sources_b = (builds[arm]["sources"] for arm in "AB")
        self.assertEqual(sources_a.keys(), sources_b.keys())
        self.assertEqual(
            [p for p in sources_a if sources_a[p] != sources_b[p]], ["cmd/monolith/monolith.go"]
        )

    def test_barrier_collect_stops_before_controls_regardless_of_input_order(self):
        models = {"gpt2": Path("gpt"), "qwen25": Path("qwen"), "llama32-3b": Path("llama")}
        with patch("barrier.run") as run, patch("barrier.one", return_value={"passed": False}):
            collect(models, Path("builds"), Path("raw"))
        self.assertEqual([call.args[0] for call in run.call_args_list], [design()["first_model"]])

    def test_direct_and_archived_barrier_journals(self):
        study = json.loads((ARCHIVE / "results.json").read_bytes())
        with TemporaryDirectory() as name:
            directory = Path(name)
            for model in study["models"]:
                nested = directory / model / "events.jsonl"
                nested.parent.mkdir()
                nested.write_bytes((ARCHIVE / (model + ".jsonl")).read_bytes())
            self.assertEqual(replay(directory), study)
            first = design()["first_model"]
            flat = directory / (first + ".jsonl")
            flat.write_bytes(journal_path(directory, first).read_bytes())
            self.assertEqual(replay(directory), study)
            flat.write_bytes(b"{}\n")
            with self.assertRaisesRegex(ValueError, "conflicting"):
                replay(directory)
            flat.unlink()
            if not study["models"][first]["passed"]:
                unexpected = directory / design()["conditional_controls"][0] / "events.jsonl"
                unexpected.parent.mkdir()
                unexpected.write_bytes(b"{}\n")
                with self.assertRaisesRegex(ValueError, "stop condition"):
                    replay(directory)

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
                ("decode", ("wave",), False),
                ("decode", ("sessions",), True),
                ("decode", ("result", "Signature", "Positions"), [135.0]),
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
