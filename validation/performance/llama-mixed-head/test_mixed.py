# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from copy import deepcopy
import unittest

import mixed


class MixedHead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.decision = mixed.load()

    def setUp(self):
        self.data = deepcopy(self.raw)
        self.rows = self.data["mixed"]["rows"]

    def test_candidate_source_digest(self):
        self.data["source"]["cmd/monolith/monolith.go"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "runtime delta"):
            mixed.compute(self.data)

    def test_truncated_telemetry(self):
        run = self.data["http"]["64"][0]
        run["host"] = run["host"][:2] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            mixed.verify(self.data, self.decision)

    def test_replay(self):
        result = mixed.verify(self.data, self.decision)
        self.assertEqual(result["mixed"]["seven"]["total"], 16)
        self.assertEqual(result["64"]["different"]["lead_gap"]["total"], 8)
        self.assertEqual(result["64"]["matching"]["last"]["total"], 12)
        self.assertNotIn("1024", result)
        self.assertIn(mixed.LATE, self.decision["misses"])
        self.assertEqual(self.decision["status"], "candidate")

    def test_no_promotion_despite_recording_the_miss(self):
        with self.assertRaisesRegex(ValueError, "issue-lag"):
            mixed.verify(self.data, self.decision, release=True)

    def test_do_not_edit_the_late_request(self):
        rows = self.data["http"]["64"][1]["rows"]
        row, = [r for r in rows if r.get("arm") == "D" and r.get("pair") == 5
                and r.get("group") == "matching"]
        row["streams"][1]["start"] = 41_000_000
        with self.assertRaisesRegex(ValueError, "must fail"):
            mixed.compute(self.data)

    def test_preserve_records_after_the_failure(self):
        self.data["http"]["64"][1]["rows"][-4]["streams"][0]["times"][0] += 1
        with self.assertRaisesRegex(ValueError, "changed rejected wave"):
            mixed.compute(self.data)

    def test_no_long_comparison_after_a_bad_send(self):
        self.data["http"]["1024"] = []
        with self.assertRaisesRegex(ValueError, "no long timing"):
            mixed.compute(self.data)

    def test_wrong_eligibility(self):
        self.rows[-1]["witness"] += 1
        with self.assertRaisesRegex(ValueError, "route"):
            mixed.compute(self.data)

    def test_crossing_a_page_is_not_candidate_growth(self):
        self.rows[3]["workspace"] += 4
        with self.assertRaisesRegex(ValueError, "workspace drift"):
            mixed.compute(self.data)

    def test_reordered_call(self):
        self.rows[4], self.rows[5] = self.rows[5], self.rows[4]
        with self.assertRaisesRegex(ValueError, "timing order"):
            mixed.compute(self.data)

    def test_missing_last_step(self):
        self.rows[3]["ns"].pop()
        with self.assertRaisesRegex(ValueError, "timing order"):
            mixed.compute(self.data)

    def test_full_mixed_logit(self):
        self.rows[-2]["logits"][1] = "f"*64
        with self.assertRaisesRegex(ValueError, "different output"):
            mixed.compute(self.data)

    def test_long_kv_drift(self):
        self.data["bits"]["rows"][-1]["Probe"][0]["KV"] = "0"*64
        with self.assertRaisesRegex(ValueError, "logits, KV"):
            mixed.compute(self.data)

    def test_missing_comparison_wave(self):
        self.data["http"]["64"].pop()
        with self.assertRaisesRegex(ValueError, "both HTTP waves"):
            mixed.compute(self.data)

    def test_interruption_is_retained(self):
        self.data["stopped"].clear()
        with self.assertRaisesRegex(ValueError, "missing interrupted launch"):
            mixed.compute(self.data)

    def test_interruption_has_a_guard_failure(self):
        self.data["stopped"][0]["host"][-2]["available"] = 42
        with self.assertRaisesRegex(ValueError, "wrong host interruption"):
            mixed.compute(self.data)

    def test_reject_stopped_sample_in_completed_wave(self):
        self.data["http"]["64"][1]["host"][-2]["available"] = 41
        with self.assertRaisesRegex(ValueError, "host guard"):
            mixed.compute(self.data)

    def test_reject_candidate(self):
        for row in self.rows[2:-1]:
            if row["arm"] == "P":
                row["ns"] = [t // 3 for t in row["ns"]]
        results, misses = mixed.compute(self.data)
        self.assertIn("mixed/seven", misses)
        self.assertIn("mixed/slowest", misses)
        record = dict(self.decision, status="candidate", results=results, misses=misses)
        mixed.verify(self.data, record)
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            mixed.verify(self.data, record, release=True)


if __name__ == "__main__":
    unittest.main()
