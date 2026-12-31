# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from copy import deepcopy
from hashlib import sha256
import json
import unittest

import study


class PairedHead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.record = study.load()

    def setUp(self):
        self.data = deepcopy(self.raw)

    def test_truncated_telemetry(self):
        run = self.data["waves"][0]
        run["host"] = run["host"][:7] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            study.verify(self.data, self.record)

    def test_archive(self):
        results = study.verify(self.data, self.record, release=True)
        self.assertEqual(results["head"]["total"], 12)
        self.assertEqual(results["decode"]["seven"]["total"], 12)
        self.assertEqual(results["http"]["matching"]["last"]["total"], 4)
        self.assertEqual(results["http"]["different"]["lead_gap"]["total"], 2)

    def test_probe_order(self):
        self.data["head"]["rows"][5]["arm"] = "V"
        with self.assertRaisesRegex(ValueError, "probe sample"):
            study.compute(self.data)

    def test_exact_source_checks(self):
        source = study.integration
        blob = (b"\t\t\t\t// The rows have been copied even if the follower cancels\n"
                b"\t\t\t\t// before the actor processes its result.\n"
                b"\t\t\t\te.stats.CoalescedTokens.Add(int64(counts[1]))\n"
                b"\t\t\t\t\te.stats.InputTokens.Add(int64(counts[i]))\n")
        previous = source.historical(blob)
        measured = {source.MAIN: sha256(previous).hexdigest(), "go.mod": "fixed"}
        digest = sha256(json.dumps(measured, sort_keys=True, separators=(",", ":")).encode())
        manifest, reviewed = digest.hexdigest(), sha256(blob).hexdigest()
        observed = {**measured, **source.LINUX_PAIR, source.MAIN: reviewed}
        self.assertIn("measured", source.check(measured, measured, manifest, reviewed, previous))
        self.assertIn("reviewed", source.check(measured, observed, manifest, reviewed, blob))
        for key in (*source.LINUX_PAIR, "go.mod", "unexpected.go"):
            with self.assertRaisesRegex(ValueError, "production sources"):
                source.check(measured, {**observed, key: "other"}, manifest, reviewed, blob)
        with self.assertRaisesRegex(ValueError, "inventory"):
            source.check({**measured, "go.mod": "other"}, observed, manifest, reviewed, blob)
        extra = blob + b"extra"
        changed = sha256(extra).hexdigest()
        with self.assertRaisesRegex(ValueError, "outside cancellation"):
            source.check(measured, {**observed, source.MAIN: changed}, manifest, changed, extra)

    def test_cross_study_output(self):
        for run in self.data["waves"]:
            for event in run["rows"]:
                if "streams" in event:
                    for stream in event["streams"]:
                        stream["text"] = "0"*64
        with self.assertRaisesRegex(ValueError, "unexpected text"):
            study.compute(self.data)

    def test_one_wave_is_incomplete(self):
        self.data["waves"].pop()
        with self.assertRaisesRegex(ValueError, "both HTTP"):
            study.compute(self.data)

    def test_one_logit_digest_and_one_kv_digest(self):
        for field in ("logits", "kv"):
            copy = deepcopy(self.data)
            row = copy["decode"]["rows"][-2]
            if field == "kv":
                row[field][1] = "0"*64
            else:
                row[field][-1][0] = "0"*64
            with self.assertRaisesRegex(ValueError, "decode mismatch"):
                study.compute(copy)

    def test_slowest_decode_step(self):
        for row in self.data["decode"]["rows"][1:]:
            if row["arm"] == "V":
                row["ns"][-1] *= 2
        _, misses = study.compute(self.data)
        self.assertIn("decode/slowest", misses)

    def test_changed_binary(self):
        self.data["binary"]["P"] = self.data["binary"]["D"]
        with self.assertRaisesRegex(ValueError, "different binary"):
            study.compute(self.data)

    def test_slow_probe_cannot_pass(self):
        for r in self.data["head"]["rows"]:
            if r["arm"] == "P":
                r["ns"] //= 10  # Keep the synthetic mutation within the host trace.
        result, misses = study.compute(self.data)
        self.assertIn("head", misses)
        record = dict(self.record, results=result, misses=misses, status="candidate")
        study.verify(self.data, record)
        with self.assertRaisesRegex(ValueError, "unmet performance criteria"):
            study.verify(self.data, record, release=True)


if __name__ == "__main__":
    unittest.main()
