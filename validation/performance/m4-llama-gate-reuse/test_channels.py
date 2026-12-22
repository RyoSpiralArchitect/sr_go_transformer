# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
from itertools import permutations
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.channels import notify


class ChannelControls(unittest.TestCase):
    def test_schedule(self):
        for mode in "GT":
            orders, plans = [], []
            for n in "12":
                rows = list(notify.schedule(mode + n))
                self.assertEqual(len(rows), 60)
                self.assertEqual(
                    Counter(a for k, _, a, _ in rows if k == "control"), dict.fromkeys(notify.ARMS, 2)
                )
                self.assertEqual(
                    Counter(a for k, _, a, _ in rows if k == "warm"), dict.fromkeys(notify.ARMS, 1)
                )
                for i in range(1, 13):
                    group = [(a, key) for k, g, a, key in rows if k == "mixed" and g == i]
                    self.assertEqual(len(set(key for a, key in group)), 1)
                    orders.append(tuple(a for a, key in group))
                    plans.append(group[0][1])
                for col in zip(*orders[-12:]):
                    self.assertEqual(Counter(col), dict.fromkeys(notify.ARMS, 3))
            self.assertCountEqual(orders, permutations(notify.ARMS))
            self.assertCountEqual(plans, range(24) if mode == "G" else ["I"] * 24)
            if mode == "G":
                self.assertEqual(Counter(map(notify.rotation, plans)), dict.fromkeys(range(4), 6))

    @staticmethod
    def fixture():
        jobs = [[i, i, 1, 64, i * 10, i * 10 + 8, i * 10 + 5, i * 10 + 99] for i in range(4)]
        step = dict(Jobs=[jobs] * 28, Joined=[150] * 28)
        return dict(
            Arm="D",
            Rotation=0,
            signature=notify.panel.SIG,
            ns=[5000] * 7,
            allocations=0,
            bytes=0,
            workspace_bytes=4096,
            Trace=[step] * 7,
        )

    def test_send_boundaries(self):
        s = self.fixture()
        notify.validate("G", "D", "I", s)
        with self.assertRaisesRegex(ValueError, "clocks"):
            notify.validate("T", "D", "I", s)
        with self.assertRaisesRegex(ValueError, "executor"):
            notify.validate("G", "S", "I", s)
        for index, bad, err in [
            (0, 2, "work"),
            (1, 0, "owner"),
            (2, 0, "receive"),
            (3, 63, "work"),
            (4, 1, "timeline"),
            (5, 21, "timeline"),
            (6, 9, "timeline"),
            (7, 151, "timeline"),
        ]:
            s = self.fixture()
            s["Trace"][0]["Jobs"][0][1][index] = bad
            with self.assertRaisesRegex(ValueError, err):
                notify.validate("G", "D", "I", s)


with patch.object(sys, "path", sys.path.copy()):
    from order.channels import score_channels as report, settle


class ChannelAnalysis(unittest.TestCase):
    def test_pre_send_is_not_dispatch_or_send_return(self):
        jobs = ChannelControls.fixture()["Trace"][0]["Jobs"][0]
        s = report.dispatch(jobs, 150)
        self.assertEqual(s["latest_delay"], 5)
        self.assertEqual(s["latest_start"], 35)
        self.assertEqual(s["spread"], 30)
        self.assertEqual(s["tail"], 21)
        self.assertEqual(s["contrast"], 0)
        jobs[0][6] += 10
        jobs[2][6] += 8
        self.assertEqual(report.dispatch(jobs, 150)["contrast"], 9)
        self.assertEqual(report.distribution(range(1, 21)), dict(median_ns=10.5, p95_ns=19))

    def test_unique_and_tied_extrema(self):
        jobs = ChannelControls.fixture()["Trace"][0]["Jobs"][0]
        jobs[2][1] = 3
        stats = report.extreme([jobs] * 3, [[4, 4, 0, 1], [0, 2, 1, 1], [0, 1, 3, 2]])
        self.assertEqual(stats["position"], [1, 1, 1, 0])
        self.assertEqual(stats["worker"], [1, 1, 0, 1])
        self.assertEqual(stats["ties"], 1)
        self.assertEqual(stats["unique_share02"], 0.5)
        self.assertEqual(stats["share02"], 2 / 3)
        self.assertIsNone(report.extreme([jobs], [[1] * 4])["unique_share02"])

    def test_start_order_and_ties(self):
        calls = [
            dict(start=[30, 20, 40, 10], delay=[30, 19, 38, 7], finish=[39, 29, 44, 22]),
            dict(start=[10, 20, 20, 30], delay=[10, 19, 18, 27], finish=[99, 40, 41, 52]),
        ]
        actual = report.start_patterns(calls)
        self.assertEqual(actual["order_one_based"], {"4213": 1})
        self.assertEqual(actual["earliest"], [0, 0, 0, 1])
        self.assertEqual(actual["tied_starts"], 1)
        self.assertEqual(actual["latest_delay_also_last"], 1)

    def test_relative_order_guard(self):
        groups = []
        for i in (1, 2):
            for idx in range(1, 13):
                order = [a for k, g, a, _ in notify.schedule("T" + str(i)) if g == idx and k == "mixed"]
                values = {a: dict(maximum=100) for a in order}
                values["D"]["maximum"] = 90
                groups.append((i, values))
        metric = report.compare(groups, "DQ", "T")["maximum"]
        self.assertTrue(metric["passed"])
        self.assertEqual(metric["wins"], 24)
        self.assertEqual(metric["ratio"], 0.90)
        for k, g in enumerate([g for _, g in groups if list(g).index("D") > list(g).index("Q")]):
            if k < 7:
                g["D"]["maximum"] = 101
        metric = report.compare(groups, "DQ", "T")["maximum"]
        self.assertEqual(metric["wins"], 17)
        self.assertEqual(metric["strata"]["after"], 1.01)
        self.assertFalse(metric["passed"])

    def test_ordinary_exclusions(self):
        rows = {}
        for tag in ("T1", "T2"):
            rows[tag] = []
            for k, g, a, key in notify.schedule(tag):
                t = dict(Q=100, S=105, D=94, P=102)[a] if k == "mixed" else 140
                rows[tag].append(
                    dict(pair=g, kind=k, arm=a, sample=dict(ns=[t * 1000000] * 7, bytes=0, allocations=0))
                )
        stats = report.summarize(rows, "T")
        self.assertEqual(stats["replication_screen"], dict(D=True, P=False))
        self.assertEqual(stats["arms"]["Q"]["steps"], 168)
        self.assertEqual(stats["arms"]["Q"]["over100"], 0)
        self.assertEqual(stats["arms"]["Q"]["forwards_per_second"], 10)
        self.assertEqual(stats["comparisons"]["DS"]["metrics"]["total"]["ratio"], 94 / 105)
        self.assertEqual(len(stats["controls"]), 8)

    def test_headroom_window(self):
        rows = [
            dict(
                power=settle.AC,
                low_power=0,
                memory=dict(free_percent=43, swapouts=15),
                elapsed_ns=i * 5000000000,
            )
            for i in range(13)
        ]
        self.assertTrue(settle.ready(rows))
        self.assertFalse(settle.ready(rows[1:]))
        with patch.dict(rows[2]["memory"], free_percent=42):
            self.assertFalse(settle.ready(rows))
        with patch.dict(rows[4]["memory"], swapouts=14):
            self.assertFalse(settle.ready(rows))
        with patch.dict(rows[6], power="Battery"):
            self.assertFalse(settle.ready(rows))


class ArchiveControl(unittest.TestCase):
    def test_preflight_separation(self):
        rows = [json.loads(l) for l in (notify.HERE / "preflight.jsonl").read_text().splitlines()]
        self.assertFalse(any(r["event"] == "sample" for r in rows))
        self.assertEqual([r["event"] for r in rows[-3:]], ["load", "ready", "stable"])
        self.assertGreater(rows[-1]["memory"]["swapouts"], rows[-2]["memory"]["swapouts"])
        with self.assertRaisesRegex(ValueError, "memory"):
            report.evaluate.read(rows, sequence=notify.schedule, verify=notify.validate)
        stable = [json.loads(l) for l in (notify.HERE / "settle.jsonl").read_text().splitlines()]
        self.assertTrue(settle.ready(stable[-13:]))

    def test_replay_guards(self):
        path, opener = report.evaluate.journal(notify.HERE)
        with opener(path, "rb") as stream:
            rows = list(map(json.loads, stream))

        def replay():
            report.evaluate.read(rows, sequence=notify.schedule, verify=notify.validate)

        sample = next(r for r in rows if r["event"] == "sample")
        with patch.dict(sample["sample"], signature={}):
            with self.assertRaisesRegex(ValueError, "signature"):
                replay()
        with patch.dict(sample["memory"], swapouts=sample["memory"]["swapouts"] + 1):
            with self.assertRaisesRegex(ValueError, "memory"):
                replay()
        with patch.dict(sample, power="unknown"):
            with self.assertRaisesRegex(ValueError, "power"):
                replay()
        with patch.dict(sample, arm="invalid"):
            with self.assertRaisesRegex(ValueError, "order drift"):
                replay()
        with patch.dict(rows[-1], parent={}):
            with self.assertRaisesRegex(ValueError, "parent"):
                replay()

    def test_exact_archive(self):
        result = report.score()
        self.assertEqual(result, notify.panel.load(notify.HERE, "result.json"))
        for arm in notify.ARMS:
            self.assertEqual(result["ordinary"]["arms"][arm]["steps"], 168)
            dist = result["diagnostic"]["arms"][arm]
            self.assertEqual(dist["calls"], 4704)
            self.assertEqual(sum(dist["latest"]["delay"]["position"]), 4704)
            if arm in "PD":
                self.assertEqual(dist["four_workers"], 4704)
                for col in dist["positions"]:
                    self.assertEqual(col["worker_counts"], [1176] * 4)


with patch.object(sys, "path", sys.path.copy()):
    from order.channels.runtime import extract, score_trace


class RuntimeTransitions(unittest.TestCase):
    def events(self):
        for i in range(8):
            yield 0, 1, i, 100 + i, "NotExist->Runnable", "", ".newChannelExecutor .runSingle "
        for i in range(4):
            yield 0, 1, 10 + i, 104 + i, "Waiting->Runnable", "", "runtime.chansend1 " + extract.GATE
        yield 0, 1, 14, 1, "Running->Waiting", "chan receive", extract.GATE
        yield 0, -1, 15, 107, "Runnable->Running", "", ""
        yield 2, -1, 20, -1, "p_active", "", ""
        yield 2, -1, 22, 105, "Runnable->Running", "", ""
        yield 1, -1, 25, 104, "Runnable->Running", "", ""
        yield 3, -1, 28, 106, "Runnable->Running", "", ""

    def test_interleaving(self):
        with patch.object(extract, "sequence", return_value=[(1, "P")]):
            rows = list(extract.reduce_trace(self.events()))
            groups = score_trace.validate_groups(rows[0])
            self.assertEqual(
                groups,
                [[[0, 0, 15, 0, -1, 0], [1, 1, 12, 0, 9, 0], [2, 2, 18, 0, -1, 0], [3, 3, 5, 1, -1, 1]]],
            )
            stat = score_trace.summary(groups)
            self.assertEqual(stat["first42"], 1)
            self.assertEqual(stat["longest"], [0, 0, 1, 0])
            self.assertEqual(stat["p_activated"], [0, 1, 0, 0])
            interrupted = list(self.events())
            interrupted.insert(13, (0, -1, 14, 999, "Runnable->Running", "", ""))
            rows = list(extract.reduce_trace(interrupted))
            self.assertEqual(score_trace.summary(rows[0]["groups"])["next_on_join_p"], [0] * 4)
            with self.assertRaisesRegex(ValueError, "unclosed"):
                list(extract.reduce_trace(interrupted[:-1]))

    def test_go_trace_lines(self):
        lines = [
            'M=123 P=0 G=41 StateTransition Time=321 GoID=67 Waiting->Runnable Reason=""',
            "Stack=",
            "\truntime.chansend1 @ 0x123",
            "\tfoo.(*kernelExecutor).sendGate @ 0x333",
            'M=456 P=-1 G=-1 StateTransition Time=330 ProcID=3 Idle->Running Reason=""',
            'M=456 P=3 G=-1 StateTransition Time=335 GoID=67 Runnable->Running Reason=""',
        ]
        steps = list(extract.transitions(lines))
        self.assertIn(extract.GATE, steps[0][-1])
        self.assertEqual(steps[1][:5], (3, -1, 330, -1, "p_active"))
        self.assertEqual(steps[2][:5], (3, -1, 335, 67, "Runnable->Running"))
        self.assertEqual(steps[2][-1], "")

    def test_partial_does_not_move_labels(self):
        group = [[i, i, i + 4, 0, -1, 0] for i in range(4)]
        self.assertEqual(score_trace.validate_groups(dict(arm="D", groups=[group[:3], group])), [group])
        shuffled = [job[:] for job in group]
        shuffled[0][0], shuffled[2][0] = 2, 0
        with self.assertRaisesRegex(ValueError, "private receiver"):
            score_trace.validate_groups(dict(arm="D", groups=[shuffled]))
        self.assertEqual(score_trace.validate_groups(dict(arm="Q", groups=[shuffled])), [shuffled])
        group[3][4] = 5
        with self.assertRaisesRegex(ValueError, "P observation"):
            score_trace.validate_groups(dict(arm="P", groups=[group]))

    def test_runtime_archive(self):
        stats = score_trace.score()
        self.assertEqual(stats, notify.panel.load(score_trace.HERE, "result.json"))
        self.assertEqual([x["events"] for x in stats["coverage"] if x["complete"] < 196], [783])
        self.assertEqual([x["calls"] for x in stats["by_arm"].values()], [392] * 4)
        self.assertEqual(
            stats["environment"]["binary"], notify.panel.load(notify.HERE, "result.json")["binaries"]["T"]
        )
