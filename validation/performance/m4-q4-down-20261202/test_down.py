# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from down import HERE, PRIOR, SPEC, journal_path, replay, verify_collection
from kernels import assess, replay_micro, replay_widths, replay_witness


class DownStudy(unittest.TestCase):
    def test_archive_and_qualification(self):
        report = assess(HERE)
        self.assertEqual(report, json.loads((HERE / "results.json").read_bytes()))
        target = report["resident"]["target"]
        self.assertEqual(target["exact_replays"], 128)
        self.assertEqual(len(target["wave_ratios"]), 4)
        self.assertEqual(list(report["resident"]["blocks"]), [name for name, _ in SPEC["order"]])
        self.assertEqual(sum(c["exact_replays"] for block in report["resident"]["blocks"].values()
                             for c in block["sessions"].values()), 512)
        self.assertEqual(report["qualified"], report["resident"]["resident_passed"]
                         and report["micro"]["passed"] and report["witness"]["matched"])

    def test_ordinary_source_and_release_identity(self):
        frozen = json.loads((PRIOR / "builds.json").read_bytes())["A"]
        builds = json.loads((HERE / "builds.json").read_bytes())
        self.assertEqual(builds["A"]["binary"], frozen["binary"])
        self.assertEqual(builds["A"]["sources"], frozen["sources"])
        a, b = [builds[k]["sources"] for k in "AB"]
        self.assertEqual(a.keys(), b.keys())
        self.assertEqual(sorted(k.split("/")[-1] for k in a if a[k] != b[k]),
                         ["monolith.go", "q4_ffn_darwin_arm64.go", "q4_ffn_darwin_arm64.s"])

    def test_reject_wrong_cpu_mode_session_and_incomplete_crossover(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "collection.json").write_bytes((HERE / "collection.json").read_bytes())
            for name, _ in SPEC["order"]:
                (directory / name).mkdir()
                (directory / name / "events.jsonl").write_bytes((HERE / (name + ".jsonl")).read_bytes())
            self.assertEqual(replay(directory), replay(HERE))
            path = journal_path(directory, "llama-second")
            original = path.read_bytes()
            copied = [json.loads(row) for row in (HERE / "llama-first.jsonl").read_bytes().splitlines()]
            next(r for r in copied if r["event"] == "stopped")["rss_kib"] += 1
            path.write_text("\n".join(map(json.dumps, copied)))
            with self.assertRaisesRegex(ValueError, "reused Llama"):
                replay(directory)
            for event, key, value in [("start", "cpu", "other"), ("start", "diagnostic", True),
                                      ("decode", "sessions", True), ("decode", "label", "?")]:
                rows = list(map(json.loads, original.splitlines()))
                next(r for r in rows if r["event"] == event)[key] = value
                path.write_text("\n".join(map(json.dumps, rows)) + "\n")
                with self.assertRaises(ValueError):
                    replay(directory)
            path.write_bytes(original.rsplit(b"\n", 2)[0] + b"\n")
            with self.assertRaises(ValueError):
                replay(directory)

    def test_reject_wrong_witness_boundary_count_route_and_bits(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "witness.jsonl"
            source = (HERE / "witness.jsonl").read_bytes()
            for index, key, value in [(3, "wide_calls", 0), (2, "wide_calls", 1), (3, "boundaries", 195),
                                      (3, "inputs", "f" * 64), (3, "outputs", "f" * 64)]:
                rows = list(map(json.loads, source.splitlines()))
                rows[index]["witness"][key] = value
                path.write_text("\n".join(map(json.dumps, rows)) + "\n")
                with self.assertRaises(ValueError):
                    replay_witness(path)
            path.write_bytes(source + b"null\n")
            with self.assertRaises(ValueError):
                replay_witness(path)

    def test_reject_missing_projection_and_wrong_micro_arm(self):
        raw = (HERE / "micro.jsonl").read_bytes()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "micro.jsonl"
            rows = list(map(json.loads, raw.splitlines()))
            rows[2]["raw"] = rows[2]["raw"].replace("Down/rows2/workers4-4", "other-4")
            path.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaises(ValueError):
                replay_micro(path)
            rows = list(map(json.loads, raw.splitlines()))
            rows[3]["arm"] = rows[2]["arm"]
            path.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaises(ValueError):
                replay_micro(path)

    def test_reject_unbound_or_overlapping_journals(self):
        blocks = json.loads((HERE / "results.json").read_bytes())["resident"]["blocks"]
        original = (HERE / "collection.json").read_bytes()
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            for key, value in (("sha256", "0" * 64), ("created_ns", 1)):
                with self.subTest(key=key):
                    records = json.loads(original)
                    records[1][key] = value
                    (directory / "collection.json").write_text(json.dumps(records))
                    with self.assertRaisesRegex(ValueError, "collection order"):
                        verify_collection(directory, blocks)

    def test_reject_unconfirmed_width_switch(self):
        source = (HERE / "widths.jsonl").read_bytes().splitlines()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "widths.jsonl"
            rows = list(map(json.loads, source))
            observed = "M4LOAD " + str(rows[0]["load_bytes"])
            self.assertIn(observed, rows[0]["raw"])
            rows[0]["raw"] = rows[0]["raw"].replace(observed, "M4LOAD 0")
            path.write_text("\n".join(map(json.dumps, rows)))
            with self.assertRaisesRegex(ValueError, "load selection"):
                replay_widths(path)
