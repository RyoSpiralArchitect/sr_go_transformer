# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check admission accounting, paired evidence and publication boundaries."""

from copy import deepcopy
import json
import unittest

import admission as audit


class AdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.record = audit.load()

    def setUp(self):
        self.data = deepcopy(self.raw)
        self.bits = self.data["bits"]["P"]["rows"]
        self.actor = self.data["actor"]["rows"]

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            audit.compute(self.data)

    def test_decision(self):
        result = audit.verify(self.data, self.record)
        for label in ("actor", "http"):
            if label in result:
                for group in audit.check.stage.GROUPS:
                    self.assertEqual(result[label][group]["follow"]["total"], 16)
        if self.record["misses"]:
            with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
                audit.verify(self.data, self.record, release=True)
        else:
            audit.verify(self.data, self.record, release=True)

    def test_release_requires_all_conditions(self):
        # Even an accurately recorded miss cannot pass publication.
        self.data["http"] = []
        for row in self.actor[1:]:
            if row["Case"]["Arm"] == "P" and row["Case"]["Group"] == "eight":
                row["Times"][1] = [t * 10 for t in row["Times"][1]]
        result, misses = audit.compute(self.data)
        self.assertIn("actor/eight/follow", misses)
        record = dict(self.record, results=result, misses=misses, status="candidate")
        audit.verify(self.data, record)
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            audit.verify(self.data, record, release=True)

    def test_source(self):
        self.data["source"]["cmd/monolith/monolith.go"] = "0"*64
        self.reject("source identity")

    def test_reference_required(self):
        del self.data["bits"]["D"]
        self.reject("independent reference")

    def test_long_last_logit(self):
        self.bits[-1]["Probe"][1]["Logits"][-1] = "0"*64
        self.reject("changed logits")

    def test_reverse_position(self):
        self.bits[8]["Probe"][0]["End"] -= 1
        self.reject("incomplete probe")

    def test_bos_only(self):
        self.bits[3]["Stats"]["coalesced_tokens"] = 0
        self.reject("actor counters")

    def test_divergent_kv(self):
        self.bits[6]["Probe"][1]["KV"] = "0"*64
        self.reject("changed logits")

    def test_partial_does_not_rejoin(self):
        self.bits[5]["Stats"]["coalesced_tokens"] += 16
        self.bits[5]["Stats"]["input_tokens"] -= 16
        self.reject("actor counters")

    def test_untimed_only(self):
        self.actor[1]["Probe"] = self.bits[1]["Probe"]
        self.reject("instrumented timing")

    def test_mixed_head(self):
        self.bits[7]["Mixed"] = 7
        self.reject("actor schedule")

    def test_tail_length(self):
        self.bits[5]["Chunks"][11][0] += 1
        self.reject("actor schedule")

    def test_private_pages(self):
        self.bits[7]["Stats"]["kv_allocated_bytes"] -= audit.check.va.PAGE
        self.reject("actor storage")

    def test_release(self):
        self.actor[2]["Stats"]["released"] -= 1
        self.reject("actor counters")

    def test_order(self):
        self.actor[5], self.actor[6] = self.actor[6], self.actor[5]
        self.reject("actor order")

    def test_missing_control(self):
        self.actor.pop()
        self.reject("actor inventory")

    def test_host(self):
        self.data["actor"]["pre"][-1]["ac"] = False
        self.reject("preflight")

    @unittest.skipUnless((audit.HERE / "decision.json").is_file(), "needs both HTTP waves")
    def test_reverse_wave(self):
        wave = self.data["http"][1]
        rows = wave["rows"]
        self.assertEqual([r["arm"] for r in rows[:2]], ["P", "D"])
        self.assertEqual([r["arm"] for r in rows[4:6]], ["P", "D"])
        rows[4], rows[5] = rows[5], rows[4]
        self.reject("changed order")
        rows[4], rows[5] = rows[5], rows[4]
        rows[-2]["code"] = 1
        self.reject("server startup or exit")
        rows[-2]["code"] = 0
        wave["host"][-1]["swapouts"] += 1
        self.reject("host guard")

    @unittest.skipUnless((audit.HERE / "decision.json").is_file(), "needs both HTTP waves")
    def test_follower_clock_and_last_output(self):
        row = self.data["http"][1]["rows"][4]
        lead, follow = row["streams"]
        inputs = json.loads((audit.HERE / "inputs.json").read_text())
        seen, hashes = audit.check.reference(inputs)
        audit.check.check(self.data["bits"]["D"], "D", inputs, seen, hashes)
        pairs, _ = audit.clients.verify(self.data["http"][1]["rows"], 1, seen)
        metrics = pairs[1, row["group"], row["pair"], row["cohort"]][row["arm"]]
        self.assertEqual(metrics["follow"], (follow["times"][0] - follow["start"]) / 1e6)
        self.assertEqual(metrics["last"], max(lead["times"][-1], follow["times"][-1]) / 1e6)
        last = follow["times"][-1]
        follow["times"][-1] = follow["times"][-2]
        self.reject("clock")
        follow["times"][-1] = last
        follow["text"] = "0" * 64
        self.reject("unexpected text or tokens")

    def test_actor_completion_order(self):
        self.actor[1]["Times"][0][4] = self.actor[1]["Times"][0][3]
        self.reject("clock")

    def test_gate_thresholds(self):
        scores = deepcopy(self.record["results"]["actor"])
        for group in scores.values():
            for record in group.values():
                record.update(wins=16, ratio=.95)
        target = scores["fifteen"]["follow"]
        target.update(wins=12, ratio=.97)
        self.assertEqual(audit.check.misses(scores), [])
        target.update(wins=11, ratio=.97000001)
        self.assertCountEqual(audit.check.misses(scores), ["fifteen/follow-wins", "fifteen/follow"])
        target.update(wins=12, ratio=.97)
        scores["single"]["lead"]["ratio"] = 1.05000001
        scores["matching"]["gap"]["ratio"] = 1.10000001
        self.assertCountEqual(audit.check.misses(scores), ["single/lead", "matching/gap"])

    def test_clients(self):
        if not self.data["http"]:
            self.assertTrue(any(f.startswith("actor/") for f in self.record["misses"]))
            self.data["http"] = [{}]
            self.reject("unexpected HTTP inventory")
            return
        http = self.data["http"][0]["rows"]
        self.assertEqual(http[4]["cohort"], "AH")
        self.assertEqual(http[4]["arm"], "D")
        http[4]["streams"][1]["start"] = 60_000_000
        results, misses = audit.compute(self.data)
        self.assertIn("http/0/D/AH/0/issue-lag", misses)
        record = dict(self.record, results=results, misses=misses, status="candidate")
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            audit.verify(self.data, record, release=True)
        http[4]["streams"][1]["start"] = 40_000_000
        self.assertNotIn("http/0/D/AH/0/issue-lag", audit.compute(self.data)[1])
        http[4]["mid"]["ticks"] = 1
        self.reject("leader must be computing")
        http[4]["mid"]["ticks"] = 0
        http[5]["delta"]["coalesced"] += 1
        self.reject("accounting")
        http[5]["delta"]["coalesced"] -= 1
        http[6]["workspace"] += 4
        self.reject("storage")
        http[6]["workspace"] -= 4
        self.data["http"].pop()
        self.reject("unexpected HTTP inventory")


if __name__ == "__main__":
    unittest.main()
