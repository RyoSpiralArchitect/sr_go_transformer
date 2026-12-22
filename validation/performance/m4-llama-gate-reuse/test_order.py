# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
import gzip
from itertools import permutations
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.analyze import HERE, breakdown, classify, journal, load, ordinary, read, score
    from order.panel import ORDERS, SIG, diagnostic, plan, schedule, validate


class OrderStudy(unittest.TestCase):
    def test_complete_cross(self):
        full = set(permutations(range(4)))
        for s in range(7):
            for layer in range(28):
                self.assertEqual({diagnostic(i, s, layer) for i in range(24)}, full)
        for i in range(24):
            for orders in plan(i):
                self.assertEqual(set(orders), full)
                for col in zip(*orders):
                    self.assertEqual(Counter(col), {v: 7 for v in range(4)})
        key = lambda b: [i for kind, group, i in schedule(b, "F") if kind == "mixed"]
        self.assertEqual(key(1), key(2)[::-1])

    def test_balanced_execution(self):
        groups = []
        for b in (1, 2):
            rows = list(schedule(b, "N"))
            self.assertEqual(Counter(k for kind, g, k in rows if kind == "control"), {a: 2 for a in ORDERS})
            seq = [tuple(k for kind, g, k in rows if kind == "mixed" and g == i) for i in range(1, 13)]
            for pos in zip(*seq):
                self.assertEqual(Counter(pos), {a: 3 for a in ORDERS})
            groups.extend(seq)
        self.assertCountEqual(groups, permutations(ORDERS))

    def test_timing_exclusions_and_gates(self):
        times = dict(I=110, R=100, C=109, V=115)
        runs = {
            "N"
            + str(b): [
                dict(kind=kind, group=group, key=k, sample=dict(ns=[times[k] if kind == "mixed" else 1] * 7))
                for kind, group, k in schedule(b, "N")
                if kind != "warm"
            ]
            for b in (1, 2)
        }
        timing = ordinary(runs)
        self.assertEqual(len(timing["controls"]), 8)
        self.assertEqual(timing["arms"]["I"]["steps"], 168)
        self.assertTrue(timing["vs_identity"]["R"]["passed"])
        self.assertFalse(timing["vs_identity"]["C"]["passed"])
        self.assertFalse(timing["vs_identity"]["V"]["passed"])
        self.assertAlmostEqual(timing["vs_identity"]["R"]["metrics"]["maximum"]["ratio"], 100 / 110)
        runs["N1"][0]["sample"]["ns"][0] = 100_000_001
        self.assertEqual(ordinary(runs)["arms"]["I"]["over100"], 1)

    @staticmethod
    def synthetic(factor):
        layers = []
        for order in plan(0)[0]:
            jobs = []
            for slot, region in enumerate(order):
                owner = slot if factor == "position" else region
                cost = 20 if owner % 2 == 0 else 10
                jobs.append([region, (slot + 1) % 4, cost, cost, cost + owner])
            layers.append(jobs)
        return layers

    def test_opposite_patterns(self):
        a, b = [breakdown([(5000, self.synthetic(k))], True) for k in ("position", "range")]
        self.assertEqual(classify([a, a]), "position")
        self.assertEqual(classify([b, b]), "range")
        self.assertEqual(classify([a, b]), "inconclusive")
        self.assertEqual(a["position"]["delta02_ns"]["cpu"], 10)
        self.assertEqual(a["range"]["delta02_ns"]["cpu"], 0)
        self.assertEqual(b["position"]["delta02_ns"]["cpu"], 0)
        self.assertEqual(b["range"]["delta02_ns"]["cpu"], 10)
        self.assertEqual(breakdown([], True), dict(steps=0, calls=0))

    def test_actual_ranges(self):
        layers = self.synthetic("position")
        sample = dict(ns=[5000] * 7, signature=SIG, Trace=[layers] * 7)
        expected = [plan(0)[0]] * 7
        validate("L", sample, expected)
        with self.assertRaisesRegex(ValueError, "bad job"):
            validate("F", sample, expected)
        with self.assertRaisesRegex(ValueError, "unexpected trace"):
            validate("N", sample, expected)
        layers[0][0][0] = 3
        with self.assertRaisesRegex(ValueError, "delivered range"):
            validate("L", sample, expected)

    def test_archive(self):
        record = score()
        self.assertEqual(record, load(HERE, "result.json"))
        self.assertEqual(record["environment"]["replays"], 214)
        for trial in record["diagnostics"].values():
            self.assertEqual(trial["all"]["calls"], 4704)
            self.assertEqual(trial["all"]["cell_count"], 1176)

    def test_archive_guards(self):
        with gzip.open(HERE / "journal.jsonl.gz", "rb") as f:
            rows = list(map(json.loads, f))
        first = next(r for r in rows if r["event"] == "sample")
        with patch.dict(first, power="unknown"):
            with self.assertRaisesRegex(ValueError, "power"):
                read(rows)
        with patch.dict(first["memory"], swapouts=first["memory"]["swapouts"] + 1):
            with self.assertRaisesRegex(ValueError, "memory"):
                read(rows)
        with patch.dict(first["sample"], signature={}):
            with self.assertRaisesRegex(ValueError, "output"):
                read(rows)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            read(rows[:-1])


with patch.object(sys, "path", sys.path.copy()):
    from order.plot import render
    from order.caller import paired, evaluate


class DeliveryFollowup(unittest.TestCase):
    def test_journal_selection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "exactly one"):
                journal(root)
            raw = root / "journal.jsonl"
            raw.touch()
            self.assertEqual(journal(root), (raw, open))
            (root / "journal.jsonl.gz").touch()
            with self.assertRaisesRegex(ValueError, "exactly one"):
                journal(root)

    def test_graph(self):
        import xml.etree.ElementTree as ET

        chart = render(load(HERE, "result.json"))
        ET.fromstring(chart)
        self.assertEqual((HERE / "order.svg").read_text(), chart)

    def test_matching(self):
        ids = []
        for tag in paired.RUNS:
            seq = list(paired.schedule(tag))
            self.assertEqual(len(seq), 30)
            labels = []
            for a, b in zip(seq[::2], seq[1::2]):
                self.assertEqual(a[:2], b[:2])
                self.assertEqual(a[3], b[3])
                if a[0] == "mixed":
                    labels.append(a[2] + b[2])
                    if tag[0] == "T":
                        self.assertEqual(a[3], "I")
                    else:
                        ids.append(a[3])
            self.assertEqual(Counter(labels), dict(QA=6, AQ=6))
        self.assertEqual(ids, list(range(24)))

    def test_caller_verified(self):
        layer = [[i, i, 0, 10, 10 + i] for i in range(4)]
        s = dict(signature=SIG, ns=[1000] * 7, Trace=[[layer] * 28] * 7, Joined=[[20] * 28] * 7)
        paired.validate("G", "Q", "I", s)
        with self.assertRaisesRegex(ValueError, "worker"):
            paired.validate("G", "A", "I", s)
        layer[3][1] = 4
        paired.validate("G", "A", "I", s)
        totals = evaluate.totals(s)
        self.assertEqual(totals["latest_start"], 3 * 196)
        self.assertEqual(totals["join"], 7 * 196)
        self.assertEqual(totals["fourth_last"], 196)
        with self.assertRaisesRegex(ValueError, "worker"):
            paired.validate("G", "Q", "I", s)
        with self.assertRaisesRegex(ValueError, "observer leak"):
            paired.validate("T", "A", "I", s)

    def test_follow_up(self):
        self.assertEqual(evaluate.score(), load(paired.HERE, "result.json"))


with patch.object(sys, "path", sys.path.copy()):
    from order.tilt import shift, score_shift


class ShiftTest(unittest.TestCase):
    def test_schedule(self):
        for tag in paired.RUNS:
            seq = list(shift.schedule(tag))
            self.assertEqual(len(seq), 45)
            orders = Counter()
            for group in range(1, 16):
                orders["".join(arm for _, g, arm, _ in seq if group == g)] += 1
            expected = Counter({"".join(p): 2 for p in permutations("BRS")})
            expected.update(("BB", "SS", "RR"))
            self.assertEqual(orders, expected)

    def test_finish_spread(self):
        # The signed differences cancel, even though the last job is late in both cases.
        offsets = ((30, 10, 30, 10), (10, 30, 10, 30))
        traces = [[[i, i, 0, 10, t] for i, t in enumerate(stamps)] for stamps in offsets]
        got = score_shift.finish_summary([dict(Trace=[traces])])
        self.assertEqual(got["calls"], 2)
        self.assertEqual(got["delta02_ns"], 0)
        self.assertEqual(got["median_spread_ns"], 20)
        self.assertEqual(got["last_by_position"], [1, 1, 0, 0])
        self.assertEqual(got["tied"], 2)

    def test_load_guard(self):
        with gzip.open(shift.HERE / "journal.jsonl.gz", "rb") as f:
            rows = list(map(json.loads, f))

        def replay():
            return evaluate.read(rows, sequence=shift.schedule, verify=shift.validate)

        _, env = replay()
        self.assertEqual(env["loading_swapouts"], dict(G1=0, T1=0, T2=6512, G2=0))
        first = next(r for r in rows if r.get("run") == "T2" and r["event"] == "stable")
        with patch.dict(first["memory"], swapouts=first["memory"]["swapouts"] + 1):
            with self.assertRaisesRegex(ValueError, "memory"):
                replay()
        sample = next(r for r in rows if r.get("run") == "G1" and r["event"] == "sample")
        with patch.dict(sample, arm="invalid"):
            with self.assertRaisesRegex(ValueError, "order drift"):
                replay()

    def test_wrong_tiles(self):
        layer = [[i, i, 0, 10, 10 + i] for i in range(4)]
        s = dict(
            signature=SIG,
            ns=[1000] * 7,
            Trace=[[layer] * 28] * 7,
            Joined=[[20] * 28] * 7,
            Assigned=[[[63, 65, 63, 65]] * 28] * 7,
        )
        shift.validate("G", "S", "I", s)
        with self.assertRaisesRegex(ValueError, "tile"):
            shift.validate("G", "R", "I", s)
        with self.assertRaisesRegex(ValueError, "tile"):
            shift.validate("G", "B", "I", s)

    def test_sign(self):
        times = dict(B=110, R=115, S=100)
        groups = {}
        for tag in ("T1", "T2"):
            groups[tag] = [
                dict(kind=kind, pair=i, arm=arm, sample=dict(ns=[times[arm] if kind == "mixed" else 1] * 7))
                for kind, i, arm, _ in shift.schedule(tag)
            ]
        stats = score_shift.summarize(groups, "T")
        for arm in "BR":
            metric = stats["comparisons"][arm]["metrics"]["maximum"]
            self.assertEqual(metric["ratio"], 100 / times[arm])
            self.assertEqual(metric["wins"], 24)
        self.assertTrue(stats["criteria_met"])

    def test_archive(self):
        result = score_shift.score()
        self.assertEqual(result, load(shift.HERE, "result.json"))
        self.assertEqual(result["environment"]["replays"], 180)
