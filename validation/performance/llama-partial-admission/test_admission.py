# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check admission accounting, paired evidence and publication boundaries."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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

    def test_truncated_telemetry(self):
        run = self.data["http"][0]
        run["host"] = run["host"][:2] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            audit.verify(self.data, self.record)

    def test_wall_offsets_are_part_of_the_record(self):
        run = self.data["actor"]
        clock = audit.audit.read(audit.HERE / "host-coverage.json")["actor"]
        audit.audit.host_samples.verify_run(run, clock)
        with self.assertRaisesRegex(ValueError, "clock mismatch"):
            audit.audit.host_samples.verify_run(run, dict(clock, wall_offsets_cs=[]))
        # Shift a UTC timestamp while leaving the monotonic sequence intact.
        clock["seconds"][2] -= 2
        with self.assertRaisesRegex(ValueError, "clock mismatch|gap in host"):
            audit.audit.host_samples.verify_run(run, clock)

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

    def test_actor_failure_stops_before_http(self):
        self.data["http"] = []
        for row in self.actor[1:]:
            if row["Case"]["Arm"] == "D" and row["Case"]["Group"] == "eight":
                row["Times"][1] = [t // 2 for t in row["Times"][1]]
        result, misses = audit.compute(self.data)
        self.assertIn("actor/eight/follow", misses)
        self.assertNotIn("http", result)

    def test_release_requires_all_conditions(self):
        # Keep all acquired clocks while making the HTTP comparator faster.
        for wave in self.data["http"]:
            for row in wave["rows"][2:-3]:
                if row["arm"] == "D" and row["group"] == "eight":
                    stream = row["streams"][1]
                    stream["times"] = [(t + stream["start"]) // 2 for t in stream["times"]]
        result, misses = audit.compute(self.data)
        self.assertIn("http/eight/follow", misses)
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
        pairs, _ = audit.clients.verify(self.data["http"][1]["rows"], 1, seen, historical=True)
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

    def test_fixed_input_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            raw = (audit.HERE / "inputs.json").read_bytes()
            (path / "manifest.json").write_bytes(raw)
            self.assertEqual(audit.clients.manifest(path), json.loads(raw))
            changed = json.loads(raw)
            changed["A64"] = changed["H64"]
            (path / "manifest.json").write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "different input manifest"):
                audit.clients.manifest(path)

    def test_capture_actual_request(self):
        clients = audit.clients
        with patch.object(clients.stagger, "request", return_value={}) as send, \
                clients.RequestPool(max_workers=1) as pool:
            task = pool.submit(send, 9000, "test 🍋", 64, 8, None)
            self.assertEqual(task.result()["input_sha256"], sha256("test 🍋".encode()).hexdigest())
            send.assert_called_once_with(9000, "test 🍋", 64, 8, None)

    def test_same_output_different_prompt(self):
        rows = self.data["http"][0]["rows"]
        with self.assertRaisesRegex(ValueError, "input hash"):
            audit.clients.verify_fresh(rows, 0)
        fixed = audit.clients.manifest()
        for row in rows[2:-3]:
            for letter, stream in zip(row["cohort"], row["streams"], strict=True):
                stream["input_sha256"] = fixed[letter + "64"]["sha"]
        audit.clients.verify_fresh(rows, 0)
        lead, follow = rows[4]["streams"]
        self.assertEqual((lead["ids"], lead["text"]), (follow["ids"], follow["text"]))
        lead["input_sha256"], follow["input_sha256"] = follow["input_sha256"], lead["input_sha256"]
        with self.assertRaisesRegex(ValueError, "input hash"):
            audit.clients.verify_fresh(rows, 0)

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
