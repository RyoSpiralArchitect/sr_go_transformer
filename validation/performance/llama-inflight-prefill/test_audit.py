# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Offline replay of independent measurements, schedule, parity and release conditions."""

from copy import deepcopy
import unittest

import audit


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.decision = audit.load()

    def setUp(self):
        self.data = deepcopy(self.raw)
        self.waves = self.data["http"]["m4-64"]
        self.row = next(v for v in self.waves[0]["rows"]
                        if v.get("group") == "matching" and v["arm"] == "P")

    def test_truncated_telemetry(self):
        run = self.data["actor"]["actor"]
        run["host"] = run["host"][:2] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            audit.verify(self.data, self.decision)

    def test_replay(self):
        result = audit.verify(self.data, self.decision)
        self.assertEqual(self.decision["status"], "candidate")
        self.assertEqual(self.decision["misses"], [
            "m4-64/different/gap", "m4-64/different/lead_gap"])
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            audit.verify(self.data, self.decision, publication=True)
        for group, n in (("matching", 12), ("different", 8), ("single", 8)):
            self.assertEqual(result["m4-64"][group]["lead"]["total"], n)
        self.assertEqual(result["intel-64"]["matching"]["last"]["total"], 4)
        self.assertEqual(result["actor"]["pair"]["lead"]["total"], 8)
        self.assertEqual("m4-1024" in result, not audit.screen(result["m4-64"]))

    def test_host_before_during_and_after(self):
        for run, field, i, name, value in (
                (self.waves[0], "pre", -4, "load", 11),
                (self.waves[0], "pre", -1, "free", 55),
                (self.waves[1], "host", 0, "available", 55),
                (self.waves[1], "host", 2, "available", 41),
                (self.waves[0], "host", -1, "ac", False),
                (self.waves[1], "host", -1, "swapouts", -1),
                (self.data["http"]["intel-64"][0], "host", 3, "busy", 1.5),
                (self.data["http"]["intel-64"][1], "host", -1, "other", 3)):
            with self.subTest(field=field, i=i, name=name):
                copy = deepcopy(run)
                copy[field][i][name] = value
                with self.assertRaises(ValueError):
                    audit.guard(copy, "m4" if copy["pre"] else "intel")

    def test_missing_interval_or_tail(self):
        for label in ("m4-64", "intel-64"):
            for cut in (slice(10, 11), slice(15, -1)):
                with self.subTest(label=label, cut=cut):
                    copy = deepcopy(self.raw)
                    del copy["http"][label][0]["host"][cut]
                    with self.assertRaisesRegex(ValueError, "host"):
                        audit.verify(copy, self.decision)

    def test_recovered_duration_and_result(self):
        run = self.data["actor"]["actor"]
        clock = audit.read(audit.HERE / "host-coverage.json")["actor/actor"]
        for change in (dict(test_pass="FAIL"), dict(returncode=1),
                       dict(seconds=[0] * len(run["host"]))):
            with self.assertRaises(ValueError):
                audit.host_samples.verify_run(run, dict(clock, **change))
        # A longer valid-looking set of request latencies cannot be
        # justified by the same wall clock.
        run["rows"][0]["load"] += 12_000_000_000
        with self.assertRaisesRegex(ValueError, "ended early"):
            audit.host_samples.verify_run(run, clock)

    def test_missing_wave(self):
        self.waves.pop()
        with self.assertRaisesRegex(ValueError, "both crossed"):
            audit.compute(self.data)

    def test_swapped_runs(self):
        rows = self.waves[0]["rows"]
        rows[4], rows[5] = rows[5], rows[4]
        with self.assertRaisesRegex(ValueError, "changed order"):
            audit.compute(self.data)

    def test_require_exact_counters(self):
        self.row["delta"].update(coalesced=47, input_tokens=81)
        with self.assertRaisesRegex(ValueError, "admission pattern"):
            audit.compute(self.data)

    def test_storage_high_water_mark(self):
        self.row["kv"] -= 3670016
        with self.assertRaisesRegex(ValueError, "high-water mark"):
            audit.compute(self.data)

    def test_arrival(self):
        self.row["mid"]["ticks"] = 1
        with self.assertRaisesRegex(ValueError, "first tick"):
            audit.compute(self.data)
        self.row["mid"]["ticks"] = 0
        self.row["streams"][1]["start"] = 60000000
        with self.assertRaisesRegex(ValueError, "issue lag"):
            audit.compute(self.data)

    def test_missing_token(self):
        self.row["streams"][1]["times"].pop()
        with self.assertRaisesRegex(ValueError, "event sequence"):
            audit.compute(self.data)

    def test_replay_rejects_text_drift(self):
        self.row["streams"][0]["text"] = "0"*64
        with self.assertRaisesRegex(ValueError, "unexpected text"):
            audit.compute(self.data)

    def test_full_logit_and_kv_digest(self):
        for key in ("Logits", "KV"):
            with self.subTest(key=key):
                data = deepcopy(self.data)
                probe = data["actor"]["P"]["rows"][-1]["Probe"][1]
                if key == "KV":
                    probe[key] = "1"*64
                else:
                    probe[key][-1] = "1"*64
                with self.assertRaisesRegex(ValueError, "logits, KV"):
                    audit.compute(data)

    def test_resealed_miss_is_not_a_release(self):
        for wave in self.data["http"]["intel-64"]:
            for event in wave["rows"]:
                # Shorten the control to keep event times within the host log.
                if event.get("group") == "matching" and event["arm"] == "D":
                    stream = event["streams"][1]
                    stream["times"] = [t // 4 for t in stream["times"]]
        result, misses = audit.compute(self.data)
        self.assertIn("intel-64/matching/follow", misses)
        record = dict(self.decision, status="candidate", results=result, misses=misses)
        audit.verify(self.data, record)
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            audit.verify(self.data, record, publication=True)
        record["status"] = "passed"
        with self.assertRaisesRegex(ValueError, "decision drift"):
            audit.verify(self.data, record)


if __name__ == "__main__":
    unittest.main()
