# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay and tamper checks for the stopped prefill-suffix experiment."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fresh
import suffix


class Receipt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.record = suffix.load()

    def setUp(self):
        self.data = deepcopy(self.raw)
        self.bits = self.data["bits"]["rows"]
        self.pair = self.data["actor"]["rows"][4]

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            suffix.compute(self.data)

    def test_candidate_source_digest(self):
        self.data["source"]["cmd/monolith/monolith.go"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "runtime delta"):
            suffix.compute(self.data)

    def test_truncated_telemetry(self):
        run = self.data["control"]
        run["host"] = run["host"][:2] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            suffix.verify(self.data, self.record)

    def test_decision(self):
        result = suffix.verify(self.data, self.record)
        self.assertEqual(self.record["misses"], ["actor/different/gap", "actor/different/lead_gap"])
        self.assertEqual(result["actor"]["pair"]["follow"]["wins"], 8)
        self.assertEqual(result["control"]["pooled"]["lead"]["total"], 12)
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            suffix.verify(self.data, self.record, release=True)

    def test_failed_controls_are_mandatory(self):
        altered = dict(self.record, status="passed", misses=[])
        with self.assertRaisesRegex(ValueError, "decision drift"):
            suffix.verify(self.data, altered)
        self.data["http"] = {"64": []}
        self.reject("stopped at the actor controls")

    def test_unrelated_actor_cannot_copy(self):
        self.bits[3]["Stats"]["coalesced_tokens"] += 1
        self.reject("actor counters")

    def test_last_logit(self):
        self.bits[5]["Probe"][1]["Logits"][-1] = "f" * 64
        self.reject("logits, KV")

    def test_final_kv(self):
        self.bits[1]["Probe"][0]["KV"] = "0" * 64
        self.reject("logits, KV")

    def test_actor_completion(self):
        self.pair["Text"][0] = "f" * 64
        self.reject("changed actor completion")

    def test_terminal_shape(self):
        self.bits[1]["Chunks"][3] = [16, 16]
        self.reject("terminal tick shape")

    def test_no_generation_copy(self):
        self.pair["Stats"]["coalesced_tokens"] = 64
        self.reject("terminal counters")

    def test_terminal_workspace(self):
        self.bits[5]["Stats"]["workspace_float_bytes"] += 4
        self.reject("terminal storage")

    def test_terminal_release(self):
        self.bits[2]["Stats"]["kv_reserved_bytes"] += 1
        self.reject("terminal counters")

    def test_screen_order(self):
        self.data["suffix"]["rows"][6]["arm"] = "P"
        self.reject("suffix trial order")

    def test_screen_parity(self):
        self.data["suffix"]["rows"][-1]["values"][1][1] = "f" * 64
        self.reject("suffix answer")

    def test_screen_cannot_select_a_loser(self):
        for row in self.data["suffix"]["rows"][1:]:
            if row["arm"] == "P":
                row["ns"][1] //= 10
        self.reject("did not win")

    def test_same_settings(self):
        self.data["control"]["rows"][-1]["Case"]["Arm"] = "T"
        self.reject("control plan")

    def test_complete_order(self):
        self.data["control"]["rows"].pop()
        self.reject("control inventory")

    def test_power(self):
        self.data["control"]["host"][1]["ac"] = False
        with self.assertRaises(ValueError):
            suffix.compute(self.data)

    def test_different_probe(self):
        self.data["probes"]["actor"] = self.data["probes"]["bits"]
        self.reject("build identity")

    def test_fresh_stops_on_losing_screen(self):
        screen = self.data["suffix"]
        for row in screen["rows"][1:]:
            if row["arm"] == "P":
                row["ns"][1] //= 10
        with patch.object(fresh.mac_probe, "read_run", return_value=screen) as read:
            with self.assertRaisesRegex(ValueError, "did not win"):
                fresh.prior(Path("."), "actor", suffix.previous())
            self.assertEqual(read.call_count, 1)

    def test_fresh_stops_on_changed_kv(self):
        self.bits[1]["Probe"][0]["KV"] = "0" * 64
        with patch.object(fresh.mac_probe, "read_run",
                          side_effect=[self.data["suffix"], self.data["bits"]]):
            with self.assertRaisesRegex(ValueError, "logits, KV"):
                fresh.prior(Path("."), "actor", suffix.previous())

    def test_fresh_control_only_after_a_timing_miss(self):
        runs = [self.data[key] for key in ("suffix", "bits", "actor")]
        base = suffix.previous()
        with patch.object(fresh.mac_probe, "read_run", side_effect=runs):
            fresh.prior(Path("."), "control", base)
        with patch.object(fresh.mac_probe, "read_run", side_effect=runs), \
                patch.object(suffix, "screen", return_value=[]):
            with self.assertRaisesRegex(ValueError, "control requires"):
                fresh.prior(Path("."), "control", base)

    def test_fresh_requires_exit_and_continuous_host_log(self):
        events = [("pre", t) for t in (0, 4, 8, 12, 16)]
        events += [("start", 16.1), ("run", 16.2), ("run", 19.2), ("end", 22)]
        rows = [dict(stage=s, at=t, ac=True, available=60, free_mib=4800,
                     load_one=4, swapouts=1) for s, t in events]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            (path / "output.log").write_text(
                '=== RUN   TestRun\n{"ns":5000000000}\n--- PASS: TestRun (5.00s)\nPASS\n')

            def read(log, code=0):
                (path / "host.jsonl").write_text(
                    "\n".join(map(json.dumps, log + [dict(returncode=code)])))
                return fresh.mac_probe.read_run(path, "TestRun")

            self.assertEqual(len(read(rows)["rows"]), 1)
            with self.assertRaisesRegex(ValueError, "exit"):
                read(rows, 1)
            with self.assertRaisesRegex(ValueError, "preflight duration"):
                read([dict(rows[0], at=1)] + rows[1:])
            with self.assertRaisesRegex(ValueError, "incomplete host"):
                read(rows[:-2] + rows[-1:])


if __name__ == "__main__":
    unittest.main()
