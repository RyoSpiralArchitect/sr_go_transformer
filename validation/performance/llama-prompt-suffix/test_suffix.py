# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay and tamper checks for the stopped prefill-suffix experiment."""

from copy import deepcopy
import unittest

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
            if row["arm"] == "T":
                row["ns"][1] *= 100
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


if __name__ == "__main__":
    unittest.main()
