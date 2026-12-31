# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Negative and positive checks on the actual archived runs."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import checks
import recheck
import study

study.paths(Path(__file__).resolve().parents[3])
import screen


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.record = recheck.load()

    def test_exact_record(self):
        results = recheck.verify(self.data, self.record)
        self.assertEqual("actor" in results, not results["isolated"]["missed"])
        self.assertEqual(results["isolated"]["distinct_inputs"], 17)
        self.assertEqual(self.data["vector_digests"][:3], self.data["vector_digests"][6:9])

    def test_expired_readiness_wait(self):
        blob = (recheck.HERE / "initial-wait.jsonl.gz").read_bytes()
        rows = [json.loads(r) for r in gzip.decompress(blob).splitlines()]
        with self.assertRaisesRegex(ValueError, "readiness coverage"):
            recheck.verify_wait(rows[1:])
        rows[0]["load_one"] = 9
        with self.assertRaisesRegex(ValueError, "load minimum"):
            recheck.verify_wait(rows)

    def test_interrupted_or_incomplete_run(self):
        for stage, trial in self.data["runs"].items():
            for kind in ("missing", "duration", "swapouts", "returncode", "partial", "battery"):
                with self.subTest(stage=stage, kind=kind):
                    sample = dict(trial)
                    host = [json.loads(v) for v in sample["host"].splitlines()]
                    if kind == "missing":
                        host.pop(7)
                    elif kind == "duration":
                        host[2]["at"] = host[1]["at"]
                    elif kind == "swapouts":
                        host[-2]["swapouts"] += 1
                    elif kind == "returncode":
                        host[-1]["returncode"] = 1
                    elif kind == "battery":
                        host[5]["ac"] = False
                    else:
                        sample["log"] = sample["log"].rstrip().removesuffix("PASS")
                    sample["host"] = "\n".join(map(json.dumps, host))
                    with self.assertRaises(ValueError):
                        recheck.replay(stage, sample)

    def test_source_and_assets(self):
        for key in ("program", "before", "after"):
            data = deepcopy(self.data)
            data["runs"]["bits"][key] = "f"*64
            with self.assertRaises(ValueError):
                recheck.verify(data, self.record)

    def test_captured_reference(self):
        trial = self.data["runs"]["bits"]
        rows = recheck.replay("bits", trial)
        ref = screen.reference()
        self.assertEqual(checks.numerical(rows, ref), self.data["captures"])
        rows[6]["Activation"] = "0"*64
        with self.assertRaisesRegex(ValueError, "input or logit drift"):
            checks.numerical(rows, ref)

    def test_recorded_decision(self):
        record = deepcopy(self.record)
        record["results"]["isolated"]["elapsed_ms"]["wins"] += 1
        with self.assertRaisesRegex(ValueError, "result drift"):
            recheck.verify(self.data, record)

    def test_cannot_publish(self):
        with tempfile.TemporaryDirectory() as d, patch.object(recheck, "HERE", Path(d)):
            (recheck.HERE / "decision.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "cannot authorize"):
                recheck.load()


if __name__ == "__main__":
    unittest.main()
