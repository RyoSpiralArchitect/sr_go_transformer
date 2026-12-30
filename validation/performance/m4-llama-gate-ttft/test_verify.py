# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Contract tests for the pinned M4 first-token study. No model or network."""

import copy
import gzip
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import verify as v


class MetricTests(unittest.TestCase):
    def test_model_check(self):
        with tempfile.TemporaryDirectory() as name:
            folder = v.Path(name)
            content = b"small model fixture"
            (folder / "test.bin").write_bytes(content)
            expected = {"test.bin": v.sha256(content).hexdigest()}
            v.check_model(folder, expected)
            with self.assertRaises(ValueError):
                v.check_model(folder, {"../test.bin": expected["test.bin"]})
            (folder / "test.bin").write_bytes(content + b"!")
            with self.assertRaises(ValueError):
                v.check_model(folder, expected)

    def test_slower_first_and_earliest_to_latest(self):
        x = {"streams": [{"times": [2_000_000, 6_000_000, 8_000_000]},
                         {"times": [5_000_000, 7_000_000, 9_000_000]}]}
        self.assertEqual(v.latency(x), {"ttft": 5, "span": 7, "gap": 4, "last": 9})
        # The median ratio is distinct from the ratio of marginal medians.
        self.assertEqual(v.summary([(1, 2), (10, 5), (11, 33)]), (10, 5, 2, 1, 3))

    def test_stream_timing(self):
        def stats(t):
            return v.stream_timing({"streams": [{"times": [n*1_000_000 for n in row]} for row in t]})

        self.assertEqual(stats([[4, 7], [1, 3]]), dict(skew=3, longest=3, separate=True))
        self.assertEqual(stats([[1, 4], [4, 5]]), dict(skew=3, longest=3, separate=False))
        self.assertEqual(stats([[2, 8], [2, 9]]), dict(skew=0, longest=7, separate=False))

    def test_decision_edges(self):
        def outcomes(stage, kind, n, clients, ratios):
            def obs(delay):
                return {"streams": [{"times": [delay, delay * 2]} for _ in range(clients)]}

            changed = (kind, n, clients)
            rows = []
            for label in [("cold", 64), ("cold", 1024), ("warm", 1024), ("sustained", 1024)]:
                for c in (1, 2):
                    key = (*label, c)
                    values = ratios if key == changed else [50, 50]
                    rows.append((key, [(obs(100_000_000), obs(v * 1_000_000)) for v in values]))
            return v.assess(stage, rows)[f"{kind}-{n}-x{clients}"]["passed"]

        # A long run can win the pooled comparison and still lose one order.
        self.assertFalse(outcomes("BK", "cold", 1024, 2, [25, 105]))
        self.assertFalse(outcomes("BP", "cold", 64, 1, [70, 70]))
        self.assertTrue(outcomes("PK", "cold", 64, 2, [103, 103]))
        self.assertFalse(outcomes("PK", "warm", 1024, 1, [80, 110]))
        self.assertTrue(outcomes("BK", "warm", 1024, 2, [97, 97]))
        self.assertTrue(outcomes("BP", "sustained", 1024, 1, [102, 104]))
        self.assertFalse(outcomes("BK", "sustained", 1024, 2, [98, 98]))


class ReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.decision = json.loads((v.HERE / "decision.json").read_text())
        cls.data = v.verify_files(v.HERE, cls.decision)

    def test_verify(self):
        subprocess.run([sys.executable, "-B", "-S", str(v.HERE / "verify.py")],
                       check=True, stdout=subprocess.PIPE)

    def test_candidate_can_be_archived_but_not_published(self):
        data = copy.deepcopy(self.data)
        decision = copy.deepcopy(self.decision)
        request = next(r for r in data["waves"]["longBK0"]["obs"]
                       if r.get("arm") == "K" and "streams" in r)
        for stream in request["streams"]:
            stream["times"] = [t * 10 for t in stream["times"]]
            stream["end"] *= 10
        decision["stages"]["BK"] = v.assess("BK", v.compare(data, "BK", {}))
        decision["missing_criteria"] = ["BK:cold-1024-x2"]
        decision["status"] = "candidate"
        # Reseal the copy so publication must check the actual timing decision.
        with tempfile.TemporaryDirectory() as name:
            study = v.Path(name) / "validation" / "performance" / v.HERE.name
            shutil.copytree(v.HERE, study)
            archive = study / "measurements.json.gz"
            archive.write_bytes(gzip.compress(json.dumps(data).encode()))
            decision["sha256"][archive.name] = v.sha256(archive.read_bytes()).hexdigest()
            (study / "decision.json").write_text(json.dumps(decision))
            sources = data["builds"]["K"]["source"]
            with patch.object(v, "HERE", study), redirect_stdout(io.StringIO()):
                with patch.object(sys, "argv", ["verify.py"]):
                    v.main()
                with patch.object(sys, "argv", ["verify.py", "HEAD"]), \
                        patch.object(v, "committed_sources", return_value=sources):
                    with self.assertRaisesRegex(ValueError, "publication requires"):
                        v.main()

    def test_bad_revision(self):
        decision = copy.deepcopy(self.decision)
        decision["revisions"]["P"] = "0"*40
        with self.assertRaises(ValueError):
            v.verify_files(v.HERE, decision)

    def test_counts_exclude_conditioning(self):
        seen = {}
        for stage in v.STAGES:
            cells = list(v.compare(self.data, stage, seen))
            self.assertEqual(len(cells), 8)
            for (kind, n, _), pairs in cells:
                count = {"cold": 8 if n == 64 else 2, "warm": 16, "sustained": 4}[kind]
                self.assertEqual(len(pairs), count)

    def test_reject_drift(self):
        run = self.data["waves"]["httpBP0"]
        for field in ("guard", "signature", "input", "order", "incomplete", "workspace"):
            with self.subTest(field=field):
                bad = copy.deepcopy(run)
                obs = bad["obs"]
                first = next(x for x in obs if x.get("kind") == "warm")
                if field == "guard":
                    bad["host"][1]["ac"] = False
                elif field == "signature":
                    first["streams"][0]["ids"] = "0"*64
                elif field == "input":
                    first["delta"]["prefix_tokens_reused"] -= 1
                elif field == "order":
                    first["pair"] += 1
                elif field == "workspace":
                    first["workspace"] += 1 << 20
                else:
                    obs.pop(-2)
                with self.assertRaises((ValueError, KeyError, RuntimeError)):
                    list(v.check_run(dict(self.data, waves={"httpBP0": bad}), "http", "BP", 0, {}))

    def test_reject_page_or_score_drift(self):
        for field in ("pages", "reserved", "before", "workspace", "kv", "logits"):
            with self.subTest(field=field):
                admission = copy.deepcopy(self.data["admission"])
                admission["P1"]["obs"][1][field] = -1
                with self.assertRaises(ValueError):
                    v.verify_admission({"admission": admission})

    def test_cohort(self):
        seen = {}
        list(v.compare(self.data, "BP", seen))
        times = v.cohort_times(self.data, seen)
        self.assertEqual(len(times), 6)
        for key, t in times.items():
            first = self.data["cohort"][key]["obs"][1]["times"]
            self.assertEqual(t, max(first[0][0], first[1][0]) / 1e6)
        for field in ("order", "times", "text", "stats"):
            with self.subTest(field=field):
                bad = copy.deepcopy(self.data["cohort"])
                x = bad["P1"]["obs"][1]
                if field == "order":
                    x["order"] = "AB"
                elif field == "times":
                    x["times"][1].pop(0)
                elif field == "text":
                    x["text"][1] = "0"*64
                else:
                    x["stats"]["ticks"] = 46
                with self.assertRaises(ValueError):
                    v.cohort_times({"cohort": bad}, seen)

    def test_completed_attempt_can_fail_final_power_sample(self):
        seen = {}
        list(v.compare(self.data, "BK", seen))
        name = "interrupted-httpKB1-1"
        rejected = self.data["interruptions"][name]
        self.assertTrue(rejected["finished"])
        self.assertFalse(rejected["eligible"])
        self.assertTrue(all(i["ac"] for i in rejected["host"][:-1]))
        self.assertFalse(rejected["host"][-1]["ac"])
        for field in ("host", "finished", "eligible", "streams"):
            with self.subTest(field=field):
                bad = copy.deepcopy(rejected)
                if field == "host":
                    bad["host"][-1]["ac"] = True
                elif field == "streams":
                    bad["obs"][1]["streams"][0]["ids"] = "0"*64
                else:
                    bad[field] = not bad[field]
                with self.assertRaises(ValueError):
                    v.verify_exclusions(dict(self.data, interruptions={name: bad}), seen)

    def test_unearned_decision(self):
        v.verify_decision(self.decision)
        for key in ("selected", "status", "missing_criteria"):
            changed = {"selected": "B", "status": "unchecked", "missing_criteria": ["fake"]}
            with self.subTest(field=key), self.assertRaises(ValueError):
                v.verify_decision(dict(self.decision, **{key: changed[key]}))

    def test_interrupted_prefix(self):
        partial = copy.deepcopy(self.data["admission"]["B0"]["obs"][:3])
        data = {"admission": self.data["admission"],
                "interruptions": {"interrupted-admissionB0-1": {"obs": partial}}}
        partial[-1]["forward_ns"] += 1
        v.verify_admission(data)
        partial[-1]["kv"] = "0"*64
        with self.assertRaises(ValueError):
            v.verify_admission(data)

    def test_reject_live_kv_drift(self):
        replay = copy.deepcopy(self.data["replay"])
        next(x for x in replay["K"] if "live" in x)["live"] = "0"*64
        with self.assertRaises(ValueError):
            v.verify_replay({"replay": replay})


if __name__ == "__main__":
    unittest.main()
