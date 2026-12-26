# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
import gzip
from itertools import permutations
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency import collect, runtime, score


class EqualWork(unittest.TestCase):
    def test_schedule(self):
        for mode in "GT":
            orders = []
            for part in "12":
                rows = list(collect.schedule(mode + part))
                self.assertEqual(len(rows), 60)
                self.assertEqual({key for _, _, _, key in rows}, {"I"})
                for kind, count in (("warm", 1), ("mixed", 12), ("control", 2)):
                    self.assertEqual(
                        Counter(a for k, _, a, _ in rows if k == kind), dict.fromkeys("AWCB", count)
                    )
                for i in range(1, 13):
                    orders.append(tuple(a for k, j, a, _ in rows if k == "mixed" and i == j))
                for column in zip(*orders[-12:]):
                    self.assertEqual(Counter(column), dict.fromkeys("AWCB", 3))
            self.assertCountEqual(orders, permutations("AWCB"))
        self.assertEqual(
            list(collect.trace_sequence()),
            [(b, a) for b, s in enumerate(("ABCW", "AWCB", "BCWA")) for a in s],
        )

    @staticmethod
    def sample(arm):
        s = dict(
            signature=collect.SIG,
            Arm=arm,
            ns=[500] * 7,
            CPU=[[100, 10]] * 7,
            workspace_bytes=64,
            bytes=10,
            allocations=1,
        )

        def step():
            r = {}
            for name, count in collect.calls(arm).items():
                poll = arm in "WB" and name not in ("Head", "Gate")
                r[name] = dict(
                    Calls=count,
                    Jobs=4 * count,
                    Attempts=3 * count if poll else 0,
                    Hits=10 if arm in "WB" and name == "Gate" else 0,
                    LongestNS=11,
                    JoinNS=20,
                )
            return r

        s["Trace"] = [step() for _ in range(7)]
        return s

    def test_properties(self):
        for a in "AWCB":
            s = self.sample(a)
            collect.validate("G", a, "I", s)
            self.assertEqual(sum(v["Calls"] for v in s["Trace"][0].values()), 141 if a in "CB" else 197)
            self.assertEqual(score.components(s), dict(user=700, system=70, cpu=770))
            with self.assertRaisesRegex(ValueError, "diagnostic"):
                collect.validate("T", a, "I", s)
            del s["Trace"]
            collect.validate("T", a, "I", s)
            with patch.dict(s, signature={}):
                with self.assertRaisesRegex(ValueError, "output"):
                    collect.validate("T", a, "I", s)
            with patch.dict(s, CPU=[[100, -1]] * 7):
                with self.assertRaisesRegex(ValueError, "CPU"):
                    collect.validate("T", a, "I", s)
            with self.assertRaisesRegex(ValueError, "request"):
                collect.validate("T", a, "R", s)

    def test_bad_jobs(self):
        s = self.sample("B")
        for field, value, err in (
            ("Jobs", 8, "work"),
            ("Calls", 84, "work"),
            ("Hits", 300, "poll"),
            ("Attempts", 1, "unexpected polling"),
            ("LongestNS", 0, "timing"),
            ("JoinNS", 510, "overlap"),
        ):
            with patch.dict(s["Trace"][1]["Gate"], {field: value}):
                with self.assertRaisesRegex(ValueError, err):
                    collect.validate("G", "B", "I", s)
        with patch.dict(s["Trace"][1]["QKV"], Attempts=0):
            with patch.dict(s["Trace"][1]["Gate"], Hits=1):
                collect.validate("G", "B", "I", s)
        wrong = self.sample("A")
        wrong["Trace"][3]["O"]["Hits"] = 1
        with self.assertRaisesRegex(ValueError, "blocking"):
            collect.validate("G", "A", "I", wrong)

    def test_thresholds(self):
        def metric(x):
            return dict(ratio=x, wins=16, strata=dict(first=0.98, second=0.98, before=0.99, after=0.99))

        m = dict(cpu=metric(1.01), typical=metric(1.01), total=metric(0.99), maximum=metric(1.01))
        self.assertTrue(score.screen(m, 0.9, 0)["passed"])
        self.assertFalse(score.screen(m, 0.9001, 0)["passed"])
        self.assertFalse(score.screen(m, 0.9, 1)["passed"])
        with patch.dict(m["total"], wins=15):
            self.assertFalse(score.screen(m, 0.9, 0)["passed"])
        m.update(total=metric(1.01), maximum=metric(0.98))
        self.assertTrue(score.screen(m, 0.8, -1)["passed"])
        with patch.dict(m["cpu"], ratio=1.01001):
            self.assertFalse(score.screen(m, 0.8, -1)["passed"])
        with patch.dict(m["maximum"]["strata"], after=1.0):
            self.assertFalse(score.screen(m, 0.8, -1)["passed"])


class WakeEvidence(unittest.TestCase):
    def events(self):
        for i in range(8):
            method = "runWindow" if 4 <= i < 7 else "run"
            yield (
                0,
                1,
                i,
                100 + i,
                "NotExist->Runnable",
                "",
                f".newResidencyExecutor .(*kernelExecutor).{method} ",
            )
        for i in range(4):
            yield i, 104 + i, 10 + i, 104 + i, "Running->Waiting", "chan receive", ""
        yield (
            0,
            1,
            18,
            104,
            "Waiting->Runnable",
            "",
            "runtime.chansend1 .(*kernelExecutor).parallel .projectGroupedGateUp ",
        )
        yield 2, -1, 22, -1, "p_active", "", ""
        yield 2, -1, 27, 104, "Runnable->Running", "", ""
        yield 2, 104, 30, 104, "Running->Waiting", "chan receive", ""
        for i in range(4):
            yield 0, 1, 31 + i, 104 + i, "Waiting->Runnable", "", "runtime.closechan "

    def test_wait_to_run(self):
        (row,) = runtime.reduce_events(self.events(), [(1, "W")])
        self.assertEqual(row["events"], [[0, "gate", 9, 0, 4]])
        self.assertEqual(row["waits"], [2, 1, 1, 1])
        self.assertEqual(row["closed"], [1] * 4)
        score.validate_events(row)
        inlined = [
            (*event[:-1], event[-1].replace("runtime.closechan ", ".(*kernelExecutor).close "))
            for event in self.events()
        ]
        self.assertEqual(runtime.reduce_events(inlined, [(1, "W")]), [row])
        with patch.dict(row, closed=[0] * 4):
            with self.assertRaisesRegex(ValueError, "unmatched"):
                score.validate_events(row)
        with patch.dict(row, events=[[0, "gate", 9, 0, 10]]):
            with self.assertRaisesRegex(ValueError, "transition"):
                score.validate_events(row)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            runtime.reduce_events(list(self.events())[:-1], [(1, "W")])
        with self.assertRaisesRegex(ValueError, "wrong receiver"):
            runtime.reduce_events(self.events(), [(1, "C")])
        missing = list(self.events())
        del missing[8]
        with self.assertRaisesRegex(ValueError, "unmatched queue"):
            runtime.reduce_events(missing, [(1, "W")])
        for field, value, error in (
            (1, 21, "sender"),
            (6, "runtime.chansend1 .other ", "unexpected send"),
        ):
            bad = list(self.events())
            send = list(bad[12])
            send[field] = value
            bad[12] = tuple(send)
            with self.assertRaisesRegex(ValueError, error):
                runtime.reduce_events(bad, [(1, "W")])

    def test_power_stop(self):
        folder = collect.HERE / "interrupted-3"
        self.assertEqual(score.power_stop(folder)["excluded"], dict(T1=60, T2=60, G1=60, G2=47))
        with gzip.open(folder / "journal.jsonl.gz") as journal:
            rows = list(map(json.loads, journal))
        with self.assertRaisesRegex(ValueError, "power"):
            score.paired_series(rows)
        with patch.dict(rows[-1], power=collect.settle.AC):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                score.paired_series(rows)

    def test_paired_sequence(self):
        with gzip.open(collect.HERE / "journal.jsonl.gz") as journal:
            rows = list(map(json.loads, journal))
        by_tag, environment = score.paired_series(rows)
        self.assertEqual(list(by_tag), ["T1", "T2", "G1", "G2"])
        self.assertEqual(environment["replays"], 240)
        rest = next(r for r in rows if r["event"] == "rest")
        for r, mutation, err in (
            (rest["memory"], dict(free_percent=42), "rest headroom"),
            (rest["memory"], dict(swapouts=rest["memory"]["swapouts"] + 1), "memory"),
            (by_tag["T2"][0], dict(low_power=1), "power"),
            (by_tag["T2"][0], dict(pair=1), "schedule"),
            (by_tag["G1"][-1], dict(run="G2"), "schedule"),
            (by_tag["G2"][5]["sample"], dict(signature={}), "output"),
            (rows[-2], dict(parent={}), "schedule"),
        ):
            with patch.dict(r, mutation), self.assertRaisesRegex(ValueError, err):
                score.paired_series(rows)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            score.paired_series(rows[:-1])
        with self.assertRaisesRegex(ValueError, "trailing"):
            score.paired_series(rows + rows[-1:])

    def test_trace_mutations(self):
        rows = [
            json.loads(line) for line in (collect.HERE / "trace/trace-run.jsonl").read_text().splitlines()
        ]
        row = next(r for r in rows if r["event"] == "sample")
        with patch.dict(row["memory"], swapouts=row["memory"]["swapouts"] + 1):
            with self.assertRaisesRegex(ValueError, "memory"):
                score.trace_guards(rows)
        with patch.dict(row, power="Battery Power"):
            with self.assertRaisesRegex(ValueError, "power"):
                score.trace_guards(rows)
        with patch.dict(row["sample"], signature={}):
            with self.assertRaisesRegex(ValueError, "output"):
                score.trace_guards(rows)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            score.trace_guards(rows[:-1])

    def test_archive(self):
        r = score.score()
        self.assertEqual(r, json.loads((collect.HERE / "result.json").read_bytes()))
        self.assertEqual(r["environment"]["replays"], 240)
        self.assertEqual(len(r["ordinary"]["controls"]), 8)
        self.assertEqual(r["ordinary"]["arms"]["A"]["steps"], 168)
        for a in "AWCB":
            trace = r["runtime"]["arms"][a]
            self.assertEqual(trace["steps"], 14)
            self.assertEqual(trace["jobs"], 14 * 4 * (141 if a in "CB" else 197))
            self.assertLessEqual(trace["wakes"], trace["jobs"])
            self.assertEqual(trace["wakes"], sum(trace["by_pass"]))
            self.assertEqual(r["diagnostic"]["arms"][a]["steps"], 168)
        with gzip.open(collect.HERE / "trace/wakeups.jsonl.gz", "rb") as f:
            self.assertEqual(len(list(f)), 12)
