# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check route separation, numerical evidence and the conditional serving decision."""

from copy import deepcopy
import unittest

import paired


class Paired(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.record = paired.load()

    def setUp(self):
        self.data = deepcopy(self.raw)
        self.bits = self.data["bits"]["rows"]
        self.actor = self.data["actor"]["rows"]

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            paired.compute(self.data)

    def test_truncated_telemetry(self):
        run = self.data["bits"]
        run["host"] = run["host"][:2] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            paired.verify(self.data, self.record)

    def test_decision(self):
        metrics = paired.verify(self.data, self.record)
        for group in ("pair", "different"):
            self.assertEqual(metrics["actor"][group]["lead"]["total"], 12)
        self.assertEqual(metrics["actor"]["together"]["follow"]["total"], 4)
        if self.record["misses"]:
            with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
                paired.verify(self.data, self.record, release=True)
        else:
            paired.verify(self.data, self.record, release=True)

    def test_route_after_matching(self):
        self.bits[1]["Mixed"] = 1
        self.reject("mixed routing")

    def test_route_for_disjoint(self):
        self.bits[4]["Mixed"] = 6
        self.reject("mixed routing")

    def test_disabled_arm(self):
        self.actor[1]["Mixed"] = 1
        self.reject("mixed routing")

    def test_untimed_only(self):
        self.actor[5]["Probe"] = self.bits[1]["Probe"]
        self.reject("instrumented timing")

    def test_input_order(self):
        self.actor[4], self.actor[3] = self.actor[3], self.actor[4]
        self.reject("actor order")

    def test_no_missing_control(self):
        self.actor.pop()
        self.reject("actor inventory")

    def test_one_logit(self):
        self.bits[2]["Probe"][0]["Logits"][4] = "f" * 64
        self.reject("logits, KV")

    def test_one_prefix(self):
        self.bits[5]["Probe"][1]["KV"] = "0" * 64
        self.reject("logits, KV")

    def test_storage(self):
        self.bits[5]["Stats"]["kv_allocated_bytes"] += 1
        self.reject("terminal storage")

    def test_independent_sampling(self):
        self.bits[1]["Chunks"][3] = [16, 16]
        self.reject("terminal tick shape")

    def test_nonrelease(self):
        self.actor[1]["Stats"]["admission_used"] = 1
        self.reject("actor counters")

    def test_host_interruption(self):
        self.data["actor"]["host"][-1]["swapouts"] += 1
        self.reject("host guard")

    def test_reference_hash(self):
        self.data["binary"]["D"] = self.data["binary"]["P"]
        self.reject("build identity")

    def test_journal(self):
        self.data["http"]["4096"] = []
        self.reject("unknown length")

    def test_falsified_outcome(self):
        record = dict(self.record, misses=["other"])
        with self.assertRaisesRegex(ValueError, "decision drift"):
            paired.verify(self.data, record)

    def test_limits_hold(self):
        result = deepcopy(self.record["results"]["actor"])
        for k in ("pair", "different"):
            for name in ("lead", "lead_last", "follow", "last", "gap", "lead_gap"):
                result[k][name].update(ratio=.9, wins=12)
        self.assertEqual(paired.actor_summary(result), [])
        result["pair"]["follow"]["wins"] = 8
        self.assertEqual(paired.actor_summary(result), ["matching/follow-wins"])
        result["pair"]["follow"]["wins"] = 9
        result["different"]["lead_gap"]["ratio"] = 1.10
        self.assertEqual(paired.actor_summary(result), [])
        result["different"]["lead_gap"]["ratio"] += 1e-6
        self.assertEqual(paired.actor_summary(result), ["different/lead_gap"])

    def test_schedule(self):
        sizes = {64: dict(matching=12, different=8, single=8), 1024: dict(matching=4, single=2)}
        scores = self.record["results"]
        for n in self.data["http"]:
            self.assertEqual({k: v["lead"]["total"] for k, v in scores[n].items()}, sizes[int(n)])
        self.data["http"].pop("64")
        self.reject("wrong conditional HTTP stage")

    def test_accounting(self):
        row = self.data["http"]["64"][0]["rows"][5]
        self.assertEqual((row["arm"], row["cohort"]), ("P", "AB"))
        row["delta"]["coalesced"] = 48
        self.reject("accounting")

    def test_partial_wave(self):
        self.data["http"]["64"].pop()
        self.reject("reversed waves")

    def test_client_clock(self):
        row = self.data["http"]["64"][0]["rows"][4]
        times = row["streams"][1]["times"]
        times[3] = times[2]
        self.reject("clock")

    def test_send_window(self):
        wave = self.data["http"]["64"][0]["rows"]
        _, _, seen, _ = paired.reference()
        for start, expected in ((39_999_999, False), (40_000_000, True),
                                (59_999_999, True), (60_000_000, False)):
            wave[4]["streams"][1]["start"] = start
            pairs, issues = paired.clients.wave(wave, 64, 0, self.data["binary"], seen)
            self.assertEqual("0/D/AB/0/issue-lag" not in issues, expected)
            self.assertEqual(len(pairs), 14)

    def test_still_in_first_tick(self):
        row = self.data["http"]["64"][1]["rows"][6]
        self.assertEqual((row["arm"], row["cohort"]), ("P", "CA"))
        row["mid"]["ticks"] = 1
        self.reject("leader must be computing")

    def test_single_does_not_observe_a_peer(self):
        row = self.data["http"]["64"][1]["rows"][5]
        self.assertEqual((row["arm"], row["cohort"]), ("D", "A"))
        row["mid"]["ticks"] = 1
        self.reject("single should not see a peer")

    def test_resident_scratch(self):
        self.data["http"]["64"][0]["rows"][5]["workspace"] += 4
        self.reject("storage high-water mark")

    def test_reply(self):
        self.data["http"]["64"][0]["rows"][5]["streams"][1]["text"] = "0" * 64
        self.reject("unexpected text or tokens")

    def test_new_binary(self):
        self.data["http"]["64"][0]["rows"][0]["binary"] = "0" * 64
        self.reject("binary, configuration or exit")

    def test_long_requires_short_success(self):
        self.data["http"]["64"][0]["rows"][4]["streams"][1]["start"] = 60_000_000
        self.reject("wrong conditional HTTP stage 1024")

    def test_accurately_recorded_failure_cannot_publish(self):
        # A complete journal with honest scores must still be rejected if
        # the last stage missed even one condition.
        self.data["http"]["1024"][0]["rows"][2]["streams"][1]["start"] = 60_000_000
        result, misses = paired.compute(self.data)
        self.assertIn("1024/0/D/AB/0/issue-lag", misses)
        record = dict(self.record, results=result, misses=misses, status="candidate")
        paired.verify(self.data, record)
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            paired.verify(self.data, record, release=True)

    def test_single_does_not_share(self):
        single = self.data["http"]["1024"][0]["rows"][7]
        self.assertEqual((single["arm"], single["cohort"]), ("P", "A"))
        single["delta"]["coalesced"] = 1
        self.reject("accounting")


if __name__ == "__main__":
    unittest.main()
