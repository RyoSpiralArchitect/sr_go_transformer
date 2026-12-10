# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Independent archive regressions and adversarial latency-audit inputs."""
import copy
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import llama_latency_audit as audit_module


HERE = Path(__file__).resolve().parent
JOURNAL = HERE / "llama" / "s1.jsonl"
RECEIPT = HERE / "llama" / "result.json"


class ArchiveRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = audit_module.analyze_archive(JOURNAL, RECEIPT)

    def test_pinned_input_provenance(self):
        provenance = self.report["provenance"]
        self.assertEqual(provenance["journal_sha256"],
                         "c624e3f2f5bbc16d7c13219280444136c65f9c65679fa67728d105e056cc90da")
        self.assertEqual(provenance["receipt_sha256"],
                         "007f4278fa90a986bd5b916c9171938f23f7461a911ec4a7fe1ef851e3b10688")
        self.assertEqual(provenance["inputs_match_reference"],
                         {"journal": True, "receipt": True})

    def test_original_advancement_gate_remains_unchanged(self):
        # This is intentionally the independent, preexisting scorer, not the
        # new audit's own formula used as its expected value.
        from llama_score import replay
        expected = replay()
        actual = self.report["original_gate"]["by_prefix"]
        for prefix in ("128", "1024"):
            for metric in ("paired_median", "ab", "ba"):
                self.assertAlmostEqual(actual[prefix][metric], expected[prefix][metric], places=14)
            for metric in ("wins", "passed"):
                self.assertEqual(actual[prefix][metric], expected[prefix][metric])
        self.assertFalse(actual["128"]["passed"])
        self.assertTrue(actual["1024"]["passed"])
        self.assertFalse(self.report["original_gate"]["all_prefixes_pass"])

    def test_typical_and_maximum_endpoints_are_not_conflated(self):
        short = self.report["prefixes"]["128"]["endpoint_summary"]
        long = self.report["prefixes"]["1024"]["endpoint_summary"]
        self.assertAlmostEqual(short["median"]["paired_median"], 0.9778574571800087, places=14)
        self.assertAlmostEqual(long["median"]["paired_median"], 0.9780736559429739, places=14)
        self.assertEqual((short["median"]["wins"], long["median"]["wins"]), (4, 4))
        self.assertAlmostEqual(short["maximum"]["paired_median"], 1.0873414923930724, places=14)
        self.assertEqual(short["maximum"]["wins"], 1)
        self.assertEqual(long["maximum"]["wins"], 4)

    def test_all_eight_pair_values_and_execution_order(self):
        expected = {
            "128": {
                "total": [1.016732141305963, 0.9788562638239608,
                          1.0258647260803666, 0.8775398120235164],
                "median": [0.9926537390808717, 0.9755888711621722,
                           0.9649985559172267, 0.9801260431978454],
            },
            "1024": {
                "total": [0.995423397886592, 0.9754880926833539,
                          0.8423887517577235, 0.8773689179576477],
                "median": [0.9936851617485086, 0.9979163125232988,
                           0.9624621501374392, 0.8422211173648015],
            },
        }
        raw = [json.loads(line) for line in JOURNAL.read_text().splitlines()]
        for prefix, values in expected.items():
            panel = self.report["prefixes"][prefix]
            pairs = panel["pairs"]
            self.assertEqual([pair["order"] for pair in pairs], ["AB", "BA", "BA", "AB"])
            self.assertEqual(len(panel["replays"]), 8)
            self.assertEqual(len(panel["by_step_position"]), 7)
            source = next(e["replays"] for e in raw
                          if e["event"] == "gate_trial" and e["prefix"] == int(prefix))
            for index, pair in enumerate(pairs):
                for metric in ("total", "median"):
                    self.assertAlmostEqual(pair["ratios"][metric], values[metric][index], places=14)
                rows = source[2 * index:2 * index + 2]
                for arm, candidate in (("a", False), ("b", True)):
                    source_row = next(row for row in rows if row["candidate"] == candidate)
                    self.assertEqual(pair[arm]["steps_ms"],
                                     [value * 1000 for value in source_row["decode"]["decode_step_seconds"]])
                difference = pair["decomposition_b_minus_a_ms"]
                self.assertAlmostEqual(difference["total"], difference["reconstructed_total"], places=10)
                self.assertAlmostEqual(difference["rounding_error"], 0, places=10)

    def test_saved_archive_contains_broad_elevation_as_well_as_spikes(self):
        pairs = self.report["prefixes"]
        short_fourth = pairs["128"]["pairs"][3]
        self.assertAlmostEqual(short_fourth["a"]["maximum_ms"], 124.831958, places=6)
        self.assertAlmostEqual(short_fourth["b"]["maximum_ms"], 76.937125, places=6)
        self.assertAlmostEqual(pairs["128"]["pairs"][2]["b"]["maximum_ms"], 95.316, places=6)
        self.assertAlmostEqual(pairs["1024"]["pairs"][2]["a"]["maximum_ms"], 151.361875, places=6)
        long_fourth = pairs["1024"]["pairs"][3]
        self.assertAlmostEqual(long_fourth["a"]["median_ms"], 102.613542, places=6)
        self.assertAlmostEqual(long_fourth["b"]["median_ms"], 86.423292, places=6)

    def test_median_and_tail_changes_cannot_change_the_sum_gate(self):
        events = [json.loads(line) for line in JOURNAL.read_text().splitlines()]
        receipt = json.loads(RECEIPT.read_text())
        for event in events:
            if event["event"] == "gate_trial":
                for row in event["replays"]:
                    row["decode"]["decode_step_seconds"] = [0.062 if row["candidate"] else 0.064] * 7
        original = audit_module.audit(events, receipt)
        for event in events:
            if event["event"] == "gate_trial":
                for row in event["replays"]:
                    if row["candidate"]:
                        # Both sum to 434 ms, but median and maximum now move
                        # in opposite directions. This must not enter the gate.
                        row["decode"]["decode_step_seconds"] = [0.050] * 4 + [0.078] * 3
        changed = audit_module.audit(events, receipt)
        self.assertEqual(original["original_gate"], changed["original_gate"])
        for prefix in ("128", "1024"):
            before = original["prefixes"][prefix]["endpoint_summary"]
            after = changed["prefixes"][prefix]["endpoint_summary"]
            self.assertEqual(before["total"], after["total"])
            self.assertLess(after["median"]["paired_median"], before["median"]["paired_median"])
            self.assertLess(before["maximum"]["paired_median"], 1)
            self.assertGreater(after["maximum"]["paired_median"], 1)

    def test_frozen_gate_preserves_legacy_arithmetic_at_the_threshold(self):
        vectors = [
            [0.075543291] * 7,
            [0.07543750828768182, 0.07976056415701815, 0.07163758684742334,
             0.0767746697398414, 0.07144667215410709, 0.07022072734159801,
             0.07567700591797538],
        ]
        observed_passes = []
        for baseline in vectors:
            with self.subTest(baseline=baseline):
                events = [json.loads(line) for line in JOURNAL.read_text().splitlines()]
                receipt = json.loads(RECEIPT.read_text())
                candidate = [value * 0.98 for value in baseline]
                # This is the arithmetic used in the frozen scorer. Computing
                # fsum after converting to milliseconds can cross 0.98 in
                # either direction for these otherwise valid synthetic inputs.
                expected_ratio = sum(candidate) / sum(baseline)
                expected_pass = expected_ratio <= 0.98
                observed_passes.append(expected_pass)
                for event in events:
                    if event["event"] == "gate_trial":
                        for row in event["replays"]:
                            row["decode"]["decode_step_seconds"] = list(candidate if row["candidate"] else baseline)
                result = audit_module.audit(events, receipt)
                for prefix in ("128", "1024"):
                    score = result["original_gate"]["by_prefix"][prefix]
                    self.assertEqual(score["paired_median"], expected_ratio)
                    self.assertEqual(score["passed"], expected_pass)
        self.assertEqual(observed_passes, [False, True])


class DecompositionTests(unittest.TestCase):
    def test_uniform_shift_changes_median_component_without_tail_excess(self):
        before = audit_module.summarize_steps([0.08] * 7)
        after = audit_module.summarize_steps([0.078] * 7)
        self.assertAlmostEqual(after["total_ms"] - before["total_ms"], -14)
        self.assertAlmostEqual(after["median_component_ms"] - before["median_component_ms"], -14)
        for summary in (before, after):
            self.assertEqual(summary["upper_excess_ms"], 0)
            self.assertEqual(summary["lower_deficit_ms"], 0)
            self.assertEqual(summary["maximum_steps"], list(range(1, 8)))

    def test_single_spike_changes_total_and_maximum_but_not_median(self):
        summary = audit_module.summarize_steps([0.08] * 6 + [0.12])
        self.assertAlmostEqual(summary["total_ms"], 600)
        self.assertAlmostEqual(summary["median_ms"], 80)
        self.assertAlmostEqual(summary["maximum_ms"], 120)
        self.assertAlmostEqual(summary["upper_excess_ms"], 40)
        self.assertAlmostEqual(summary["lower_deficit_ms"], 0)
        self.assertAlmostEqual(summary["without_maximum_total_ms"], 480)
        self.assertEqual(summary["maximum_steps"], [7])

    def test_both_sides_of_median_are_required_for_exact_identity(self):
        summary = audit_module.summarize_steps([0.06, 0.07, 0.075, 0.08, 0.085, 0.09, 0.14])
        self.assertAlmostEqual(summary["total_ms"], 600)
        self.assertAlmostEqual(summary["median_component_ms"], 560)
        self.assertAlmostEqual(summary["upper_excess_ms"], 75)
        self.assertAlmostEqual(summary["lower_deficit_ms"], 35)
        self.assertAlmostEqual(summary["p25_ms"], 72.5)
        self.assertAlmostEqual(summary["p75_ms"], 87.5)
        self.assertAlmostEqual(summary["iqr_ms"], 15)
        self.assertAlmostEqual(summary["mad_ms"], 10)

    def test_equal_maxima_remove_one_observation_and_preserve_all_positions(self):
        summary = audit_module.summarize_steps([0.08] * 5 + [0.12] * 2)
        self.assertEqual(summary["maximum_steps"], [6, 7])
        self.assertAlmostEqual(summary["without_maximum_total_ms"], 520)
        self.assertEqual(summary["count"], 7)
        self.assertEqual(len(summary["steps_ms"]), 7)


class ArchiveValidationTests(unittest.TestCase):
    def setUp(self):
        self.events = [json.loads(line) for line in JOURNAL.read_text().splitlines()]
        self.receipt = json.loads(RECEIPT.read_text())

    def trial(self, prefix=128):
        return next(e for e in self.events
                    if e["event"] == "gate_trial" and e["prefix"] == prefix)

    def reject(self):
        with self.assertRaises(ValueError):
            audit_module.audit(self.events, self.receipt)

    def test_missing_and_duplicate_events_are_not_silently_pooled(self):
        original = copy.deepcopy(self.events)
        for index in range(len(original)):
            with self.subTest(operation="missing", index=index):
                self.events = copy.deepcopy(original)
                del self.events[index]
                self.reject()
            with self.subTest(operation="duplicate", index=index):
                self.events = copy.deepcopy(original)
                self.events.insert(index, copy.deepcopy(self.events[index]))
                self.reject()

    def test_reordered_prefix_blocks_and_replays_are_rejected(self):
        original = copy.deepcopy(self.events)
        self.events = original[:1] + original[5:9] + original[1:5] + original[9:]
        self.reject()
        self.events = copy.deepcopy(original)
        rows = self.trial()["replays"]
        rows[0], rows[1] = rows[1], rows[0]
        self.reject()

    def test_replay_count_is_exact(self):
        original = copy.deepcopy(self.events)
        for count in (0, 6, 7, 9):
            with self.subTest(count=count):
                self.events = copy.deepcopy(original)
                rows = self.trial()["replays"]
                rows[:] = (rows + [copy.deepcopy(rows[-1])])[:count]
                self.reject()

    def test_candidate_flags_are_booleans_and_grouped_calls_are_exact(self):
        original = copy.deepcopy(self.events)
        for field, value in (("candidate", 0), ("candidate", "false"),
                             ("candidate", None), ("calls", True),
                             ("calls", 1), ("calls", 196)):
            with self.subTest(field=field, value=value):
                self.events = copy.deepcopy(original)
                self.trial()["replays"][0][field] = value
                self.reject()
        for count in (0, 195, 197, 196.0, True):
            with self.subTest(candidate_calls=count):
                self.events = copy.deepcopy(original)
                self.trial()["replays"][1]["calls"] = count
                self.reject()

    def test_timing_values_must_be_finite_positive_numbers(self):
        original = copy.deepcopy(self.events)
        for value in (float("nan"), float("inf"), float("-inf"),
                      0, -0.001, True, False, "0.08", None):
            with self.subTest(value=repr(value)):
                self.events = copy.deepcopy(original)
                self.trial()["replays"][1]["decode"]["decode_step_seconds"][2] = value
                self.reject()

    def test_timing_cardinality_is_seven_for_every_replay(self):
        original = copy.deepcopy(self.events)
        for index in range(8):
            for count in (0, 6, 8):
                with self.subTest(replay=index, count=count):
                    self.events = copy.deepcopy(original)
                    steps = self.trial()["replays"][index]["decode"]["decode_step_seconds"]
                    steps[:] = (steps + [steps[0]])[:count]
                    self.reject()

    def test_each_replay_must_match_the_ordinary_output(self):
        original = copy.deepcopy(self.events)
        replacements = {
            "logits_sha256": "0" * 64,
            "kv_sha256": "1" * 64,
            "token_ids": [[3350, 279, 2316, 315, 264, 2363, 814, 1]],
            "kv_payload_bytes": 1,
        }
        for prefix in (128, 1024):
            for index in range(8):
                for field, value in replacements.items():
                    with self.subTest(prefix=prefix, replay=index, field=field):
                        self.events = copy.deepcopy(original)
                        self.trial(prefix)["replays"][index]["decode"][field] = copy.deepcopy(value)
                        self.reject()

    def test_equal_malformed_outputs_still_fail_validation(self):
        original = copy.deepcopy(self.events)
        for field, value in (("logits_sha256", "not-a-digest"),
                             ("kv_sha256", ""), ("kv_payload_bytes", True),
                             ("token_ids", [[True] * 8]),
                             ("token_ids", [[0] * 7])):
            with self.subTest(field=field, value=value):
                self.events = copy.deepcopy(original)
                ordinary = next(e for e in self.events
                                if e["event"] == "measurement" and e["prefix"] == 128)
                ordinary["decode"][field] = copy.deepcopy(value)
                for row in self.trial()["replays"]:
                    row["decode"][field] = copy.deepcopy(value)
                self.reject()

    def test_start_configuration_and_baseline_identity_are_validated(self):
        original = copy.deepcopy(self.events)
        for field, value in (("sessions", 2), ("workers", 3),
                             ("format", "f32"), ("lengths", [1024, 128])):
            with self.subTest(field=field):
                self.events = copy.deepcopy(original)
                self.events[0][field] = value
                self.reject()
        self.events = copy.deepcopy(original)
        self.receipt["revision"] = "0" * 40
        self.reject()


class CommandLineTests(unittest.TestCase):
    def run_audit(self, *arguments, cwd):
        return subprocess.run([sys.executable, "-B", "-S", str(HERE / "llama_latency_audit.py"),
                               *map(str, arguments)], cwd=cwd, capture_output=True, text=True,
                              check=False, timeout=30)

    def test_default_cli_is_read_only_and_reproducible(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.run_audit(cwd=directory)
            second = self.run_audit(cwd=directory)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(first.stdout, second.stdout)
            self.assertEqual(json.loads(first.stdout), audit_module.analyze_archive(JOURNAL, RECEIPT))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_invalid_input_does_not_create_output_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "partial.jsonl"
            bad.write_text("\n".join(JOURNAL.read_text().splitlines()[:-1]) + "\n")
            destination = Path(directory) / "output"
            result = self.run_audit("--journal", bad, "--receipt", RECEIPT,
                                    "--output-dir", destination, cwd=directory)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse(destination.exists())
            self.assertNotIn("Traceback", result.stderr)

    def test_duplicate_keys_and_nonstandard_json_constants_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "bad.jsonl"
            for source in ('{"event":"start","event":"complete"}\n',
                           '{"event":"start","time":NaN}\n',
                           '{"event":"start","time":Infinity}\n'):
                with self.subTest(source=source):
                    bad.write_text(source)
                    with self.assertRaises(ValueError):
                        audit_module.read_jsonl(bad)

    def test_output_directory_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "output"
            first = self.run_audit("--output-dir", destination, cwd=directory)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual({p.name for p in destination.iterdir()},
                             {"audit.json", "audit.md", "steps.csv"})
            before = {p.name: p.read_bytes() for p in destination.iterdir()}
            second = self.run_audit("--output-dir", destination, cwd=directory)
            self.assertEqual(second.returncode, 2, second.stderr)
            self.assertEqual(before, {p.name: p.read_bytes() for p in destination.iterdir()})

    def test_emitted_files_reconstruct_every_saved_step_and_reproduce_report(self):
        raw = [json.loads(line) for line in JOURNAL.read_text().splitlines()]
        expected = []
        for event in raw:
            if event["event"] != "gate_trial":
                continue
            for replay, row in enumerate(event["replays"], 1):
                times = row["decode"]["decode_step_seconds"]
                for step, seconds in enumerate(times, 1):
                    expected.append((event["prefix"], replay, step,
                                     "B" if row["candidate"] else "A", seconds * 1000,
                                     seconds == max(times)))
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "output"
            result = self.run_audit("--output-dir", destination, cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            with (destination / "steps.csv").open(newline="") as source:
                rows = list(csv.DictReader(source))
            self.assertEqual(len(rows), 112)
            self.assertEqual(len({(r["prefix"], r["replay"], r["step"]) for r in rows}), 112)
            for row, (prefix, replay, step, variant, milliseconds, is_maximum) in zip(rows, expected):
                self.assertEqual((int(row["prefix"]), int(row["replay"]), int(row["step"]), row["variant"]),
                                 (prefix, replay, step, variant))
                self.assertAlmostEqual(float(row["milliseconds"]), milliseconds, places=6)
                self.assertEqual(row["is_maximum"], str(is_maximum))
                self.assertEqual(int(row["pair"]), (replay - 1) // 2 + 1)
                self.assertEqual(row["order"], ["AB", "BA", "BA", "AB"][(replay - 1) // 2])
                self.assertEqual(int(row["gate_global_replay"]), replay + (8 if prefix == 1024 else 0))
                self.assertEqual(int(row["event_ordinal"]), 9 if prefix == 1024 else 5)
            report = json.loads((destination / "audit.json").read_text())
            self.assertEqual(report, audit_module.analyze_archive(JOURNAL, RECEIPT))
            self.assertEqual((destination / "audit.md").read_text(), audit_module.render_markdown(report))
            repeat = Path(directory) / "repeated"
            result = self.run_audit("--output-dir", repeat, cwd=directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ("audit.json", "audit.md", "steps.csv"):
                self.assertEqual((destination / name).read_bytes(), (repeat / name).read_bytes())

    def test_changed_valid_input_does_not_inherit_the_frozen_data_narrative(self):
        events = [json.loads(line) for line in JOURNAL.read_text().splitlines()]
        for event in events:
            if event["event"] == "gate_trial":
                for row in event["replays"]:
                    row["decode"]["decode_step_seconds"] = [0.08 if row["candidate"] else 0.1] * 7
        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "different.jsonl"
            journal.write_text("".join(json.dumps(event) + "\n" for event in events))
            report = audit_module.analyze_archive(journal, RECEIPT)
            self.assertFalse(report["provenance"]["inputs_match_reference"]["journal"])
            for prefix in ("128", "1024"):
                for endpoint in ("median", "maximum", "total"):
                    score = report["prefixes"][prefix]["endpoint_summary"][endpoint]
                    self.assertAlmostEqual(score["paired_median"], 0.8)
                    self.assertEqual(score["wins"], 4)
            markdown = audit_module.render_markdown(report)
            self.assertNotIn("candidate maxima are longer in three of four pairs", markdown)
            self.assertNotIn("pair 4's baseline median is elevated across multiple steps", markdown)


if __name__ == "__main__":
    unittest.main()
