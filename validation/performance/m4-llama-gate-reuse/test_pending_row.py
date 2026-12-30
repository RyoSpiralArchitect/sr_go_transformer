# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
import copy
import gzip
from itertools import permutations
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.row import (
        build,
        panel,
        report,
        bounds,
        parity,
        edges,
        pair,
        dual,
        machine,
        load_order,
    )


class PendingRows(unittest.TestCase):
    def test_workspace_class(self):
        root = report.HERE
        references = panel.load(root.parent / "confirm" / "cli", "config.json")["builds"]
        for folder in (root, root / "static"):
            references.update({a: v["build"] for a, v in panel.load(folder, "bounds.json").items()})
        sizes = dict(M=18808, F=18872, R=18872, B=18848, D=18848, Z=18848)
        rows = list(map(json.loads, (root / "layout.jsonl").read_text().splitlines()))
        self.assertEqual([r["arm"] for r in rows], list(sizes))
        for row in rows:
            arm = row["arm"]
            self.assertEqual(row["runtime"], references[arm]["runtime"])
            self.assertEqual(row["probe"], panel.probe.sha(root / "workspace_class.go.txt"))
            sample = row["observed"]
            self.assertEqual(sample["Version"], "go1.27.1")
            self.assertEqual(sample["ObjectSize"], sizes[arm])
            self.assertEqual(len(sample["Rounds"]), 10)
            for i, reading in enumerate(sample["Rounds"]):
                n = 128 if i % 2 else 0
                self.assertEqual(reading, dict(Objects=n, Mallocs=n, Bytes=n * 19072))

    def test_reversal_stop(self):
        root = report.HERE / "reversal" / "interrupted"
        data = load_order.stopped(root)
        self.assertEqual(data, panel.load(root, "result.json"))
        self.assertEqual(data["load_order"], ["F", "Z"])
        self.assertEqual(data["reference"]["load_order"], ["Z", "F"])
        self.assertEqual(data["replays"], 0)
        self.assertEqual(data["stopped"]["swapouts"] - data["initial"]["swapouts"], 55044)
        self.assertNotIn("io", data)
        self.assertEqual(data["reference"]["io"], dict(F=[0, 0], Z=[11, 0]))
        with self.assertRaisesRegex(ValueError, "memory guard"):
            load_order.score(root)
        with self.assertRaises(ValueError):
            pair.order("B", True)

    def test_static_pair(self):
        root = report.HERE / "static"
        data = pair.score(root, "Z")
        self.assertEqual(data, panel.load(root, "result.json"))
        self.assertEqual(data["environment"]["replays"], 108)
        self.assertEqual({k for k, v in data["checks"].items() if not v}, {"io"})
        self.assertFalse(data["passed"])
        self.assertFalse(data["speed"]["passed"])
        self.assertEqual(data["io"], dict(F=[0, 0], Z=[11, 0]))
        self.assertTrue(all(e["pair"] == 0 for e in data["io_events"]))
        self.assertEqual(data["cells"]["target"]["ratios"]["total"]["wins"], 13)
        for r in data["first_target"].values():
            self.assertEqual(r["F"]["bytes"] - r["Z"]["bytes"], 131072)
            self.assertEqual(r["F"]["allocations"] - r["Z"]["allocations"], 1)
        for candidate, reverse in (("Z", True), ("B", False), ("B", True)):
            with self.assertRaises(ValueError):
                pair.score(root, candidate, reverse=reverse)
        control = load_order.collection(root, False)
        self.assertEqual(control["worst"]["Z"]["observed"]["ns"], 621451209)
        self.assertEqual(control["worst"]["Z"]["partner"]["ns"], 181736917)
        self.assertEqual(control["by_phase"]["Z"]["warm"]["faults"], 11)

    def test_static_specialization(self):
        root = report.HERE / "static"
        builds = pair.manifests("Z")
        self.assertEqual(list(builds), ["Z", "F"])
        self.assertEqual(list(pair.manifests()), ["F", "B"])
        self.assertEqual(builds["F"], pair.manifests()["F"])
        route = panel.load(root, "bounds.json")["Z"]
        bounds.verify("Z", route["cases"])
        self.assertEqual(route["build"]["runtime"], builds["Z"]["diagnostic"]["runtime"])
        receipt = panel.load(root, "machine.json")
        self.assertEqual(receipt["binaries"], {a: m["binary_sha256"] for a, m in builds.items()})
        sizes = {
            "FP16_3": 3776,
            "FP16_4": 4192,
            "FP32_3": 2816,
            "FP32_4": 3232,
            "FP16_range": 2080,
            "FP32_range": 2080,
        }
        self.assertEqual(set(receipt["symbols"]), set(sizes))
        for key, entry in receipt["symbols"].items():
            self.assertTrue(entry["same_counts"])
            self.assertFalse(entry["same_words"])
            self.assertEqual(entry["F"]["mnemonic_sha256"] == entry["Z"]["mnemonic_sha256"], key != "FP32_3")
            for arm in "FZ":
                stats = entry[arm]
                self.assertEqual(stats["symbol_bytes"], sizes[key])
                self.assertEqual(sum(stats[k] for k in ("zeros", "nops", "mnemonics")) * 4, sizes[key])
        self.assertIsNone(
            machine.parse("TEXT test.attendSharedKV[go.shape.[1]test.pendingKVHead[go.shape.float32]](SB)")
        )
        with self.assertRaises(ValueError):
            machine.parse("TEXT test.attentionSharedKVRange[go.shape.uint16](SB)\n f:1 0x1234 ffffffff ?")
        for cell in panel.previous.CELLS:
            for batch in (1, 2):
                want = [(i, "Z" if a == "B" else a) for i, a in pair.schedule(batch, cell)]
                self.assertEqual(list(pair.schedule(batch, cell, "Z")), want)

    def test_fresh_workspaces(self):
        complete = panel.load(report.HERE, "result.json")["first_target"]
        direct = panel.load(report.HERE / "pair", "result.json")["first_target"]
        self.assertEqual(["".join(v) for v in complete.values()], ["FRBD", "DBRF"])
        self.assertEqual(["".join(v) for v in direct.values()], ["FB", "BF"])
        for cell in (*complete.values(), *direct.values()):
            for arm, sample in cell.items():
                self.assertEqual(sample["workspace_bytes"], 652400)
                self.assertEqual(sample["bytes"] - cell["B"]["bytes"], build.SCRATCH[arm])
                self.assertEqual(sample["allocations"] - cell["B"]["allocations"], int(arm in "FR"))

    def test_dual_control(self):
        root = report.HERE / "dual"
        data = dual.score(root)
        self.assertEqual(data, panel.load(root, "result.json"))
        self.assertEqual(
            data["header"]["oracle"], "776540a0665afd980dde20a9a61f11385d2b56c37887c7f88736b9f65cef94e5"
        )
        self.assertEqual(data["io"], dict.fromkeys("FB", dict(faults=0, inputs=0)))
        self.assertEqual(data["header"]["ids"], panel.previous.fixture("dual")[1]["ids"][:7])
        self.assertEqual(data["calls_per_block"], 112)
        self.assertEqual(Counter(r["arm"] for r in data["controls"]), {"F": 4, "B": 4})
        self.assertEqual(len(list(dual.schedule())), 68)
        env, log = edges.read_probe(root, dual.manifest(root), "dual.log")
        for field, value in (("order", {}), ("faults", -1), ("ns", 0)):
            corrupt = list(log)
            corrupt[1] = json.dumps(dict(json.loads(corrupt[1]), **{field: value}))
            with (
                patch.object(edges, "read_probe", return_value=(env, corrupt)),
                self.assertRaises(ValueError),
            ):
                dual.score(root)

    def test_direct_pair(self):
        root = report.HERE / "pair"
        data = pair.score(root)
        self.assertEqual(data, panel.load(root, "result.json"))
        self.assertEqual(data["environment"]["replays"], 108)
        runtime = pair.manifests()["B"]["diagnostic"]["runtime"]
        self.assertEqual(runtime, parity.verify(report.HERE / "cli")["build"]["runtime"])
        self.assertEqual(data["io"], dict(F=[13, 0], B=[0, 0]))
        self.assertEqual({e["cell"] for e in data["io_events"]}, {"short", "target"})
        self.assertEqual(sum(e["faults"] for e in data["io_events"]), 13)
        self.assertEqual({k for k, v in data["checks"].items() if not v}, {"io", "dual"})
        self.assertFalse(data["passed"])
        self.assertFalse(data["speed"]["passed"])
        with patch.object(pair.audit, "decision", return_value=dict(checks=dict(elapsed=True), passed=True)):
            self.assertFalse(pair.score(root)["speed"]["passed"])
        target = data["cells"]["target"]
        self.assertEqual(Counter(c["arm"] for c in target["controls"]), {"F": 4, "B": 4})
        self.assertEqual(target["ratios"]["total"]["wins"], 14)
        self.assertEqual({a: v["steps"] for a, v in target["arms"].items()}, {"F": 168, "B": 168})
        with gzip.open(root / "journal.jsonl.gz", "rt") as source:
            samples = [json.loads(row) for row in source]
        changed = next(r for r in samples if r["event"] == "sample" and r["cell"] == "dual")
        for field, value in (("sample", dict(changed["sample"], IO=[])), ("pair", 99), ("arm", "?")):
            with patch.dict(changed, {field: value}), self.assertRaises(ValueError):
                pair.read(samples, panel.stable(root))

    def test_page_boundary(self):
        root = report.HERE / "edges"
        initial = panel.stable(root / "first")
        fail = list(map(json.loads, (root / "first" / "journal.jsonl").read_text().splitlines()))
        self.assertEqual(fail[0]["initial"], initial)
        self.assertEqual(fail[0]["binary"], panel.load(root / "first", "E.json")["binary_sha256"])
        self.assertEqual(fail[-1]["code"], 2)
        self.assertIn("index out of range", (root / "first" / "edges.log").read_text())
        self.assertNotEqual(fail[0]["binary"], panel.load(root, "E.json")["binary_sha256"])
        data = edges.score(root)
        self.assertEqual(data, panel.load(root, "result.json"))
        self.assertEqual(
            data["header"]["oracle"], "21e2ad7d7d1eeea5ae9f7507a6ebdad1b3e65d2137bc3004da4a6f2ff2592181"
        )
        for pos in (1023, 1024):
            seq = [r["Arm"] for r in edges.schedule() if r["Pair"] and r["Pos"] == pos]
            self.assertCountEqual(
                [tuple(seq[i : i + 4]) for i in range(0, len(seq), 4)], permutations("FRBD")
            )

    def test_completion(self):
        root = report.HERE / "cli"
        verified = parity.verify(root)
        static = report.HERE / "static"
        z = parity.verify(static / "cli")
        self.assertEqual(z, panel.load(static / "cli", "result.json"))
        self.assertEqual(z["build"], panel.load(static, "bounds.json")["Z"]["build"])
        self.assertEqual(z["signature"], verified["signature"])
        self.assertNotEqual(z["build"]["runtime"], verified["build"]["runtime"])
        self.assertEqual(verified, panel.load(root, "result.json"))
        self.assertEqual(verified["signature"]["completion"], 64)
        self.assertEqual(verified["signature"]["prompt"], 1024)
        self.assertEqual(verified["build"], panel.load(report.HERE, "bounds.json")["B"]["build"])
        self.assertEqual(verified["build"]["arm"], report.score()["decision"]["preferred"])
        with patch.object(parity.main, "expected", return_value=dict(verified["signature"], raw="different")):
            with self.assertRaises(ValueError):
                parity.verify(root)

    def test_completed_replay(self):
        stored = panel.load(report.HERE, "result.json")
        self.assertEqual(stored, report.score())
        self.assertEqual(stored["environment"]["replays"], 200)
        self.assertEqual(stored["decision"]["preferred"], "B")
        self.assertFalse(any(d["speed"]["passed"] for d in stored["decision"]["arms"].values()))
        with gzip.open(report.HERE / "journal.jsonl.gz", "rt") as source:
            data = list(map(json.loads, source))
        initial = panel.stable(report.HERE)
        changed = next(
            r for r in data if r.get("event") == "sample" and r["mode"] == "T2" and r["cell"] == "dual"
        )
        with patch.dict(changed["memory"], swapouts=initial["swapouts"] + 1), self.assertRaises(ValueError):
            report.read(data, initial)
        with patch.dict(changed["sample"], StagedBytes=4096), self.assertRaises(ValueError):
            report.read(data, initial)
        with self.assertRaises(ValueError):
            report.read(data[:-1], initial)
        with self.assertRaises(ValueError):
            report.read(data + data[-1:], initial)

    def test_actual_route(self):
        stored = panel.load(report.HERE, "bounds.json")
        for arm in "RBD":
            receipt = stored[arm]
            self.assertEqual(receipt["build"]["arm"], arm)
            lines = receipt["cases"]
            bounds.verify(arm, lines)
            for i in range(len(lines)):
                altered = list(lines)
                columns = altered[i].split()
                columns[1] = "true" if columns[1] == "false" else "false"
                altered[i] = " ".join(columns)
                with self.assertRaises(ValueError):
                    bounds.verify(arm, altered)

    def test_schedule(self):
        for cell, count in (("short", 20), ("target", 60), ("dual", 20)):
            orders = []
            for batch in (1, 2):
                rows = list(panel.schedule(batch, cell))
                self.assertEqual(len(rows), count)
                self.assertEqual(Counter(a for k, _, a in rows if k == "warm"), dict.fromkeys("FRBD", 1))
                for i in range(1, 13 if cell == "target" else 5):
                    order = tuple(a for k, j, a in rows if k == "mixed" and j == i)
                    self.assertEqual(sorted(order), sorted("FRBD"))
                    orders.append(order)
            if cell == "target":
                self.assertCountEqual(orders, permutations("FRBD"))

    def test_stop(self):
        stopped = report.interrupted()
        self.assertEqual(stopped, panel.load(report.HERE / "interrupted", "result.json"))
        warm = stopped["first_target"]
        self.assertEqual({s["workspace_bytes"] for s in warm.values()}, {652400})
        for arm in "FRBD":
            self.assertEqual(warm[arm]["bytes"] - warm["B"]["bytes"], build.SCRATCH[arm])
            self.assertEqual(warm[arm]["allocations"] - warm["B"]["allocations"], int(arm in "FR"))
        self.assertEqual(stopped["verified_before_stop"], 34)
        self.assertTrue(stopped["last_match"])
        self.assertEqual(stopped["stopped"]["swapouts"] - stopped["before"], 3512)
        with gzip.open(report.HERE / "interrupted/journal.jsonl.gz", "rt") as source:
            rows = list(map(json.loads, source))
        initial = panel.stable(report.HERE / "interrupted")
        with self.assertRaises(ValueError):
            report.read(rows, initial)
        rows[-1]["memory"]["swapouts"] = initial["swapouts"]
        with self.assertRaises(ValueError):
            report.read(rows, initial, stopped=True)

    def test_load_stop(self):
        stopped = report.unloaded()
        self.assertEqual(stopped["replays"], 0)
        self.assertGreater(stopped["ready"]["swapouts"], stopped["initial"])
        self.assertGreater(stopped["stopped"]["swapouts"], stopped["ready"]["swapouts"])
        old, new = (panel.load(report.HERE, a + ".json") for a in "TS")
        self.assertEqual(old["diagnostic"]["runtime"], new["diagnostic"]["runtime"])
        self.assertNotEqual(old["binary_sha256"], new["binary_sha256"])

    def test_evidence(self):
        with gzip.open(report.HERE / "interrupted/journal.jsonl.gz", "rt") as source:
            rows = [
                r for r in map(json.loads, source) if r.get("cell") == "target" and r.get("kind") == "warm"
            ]
        self.assertEqual([r["arm"] for r in rows], list("FRBD"))
        _, want = panel.previous.fixture("target")
        for r in rows:
            arm, s = r["arm"], r["sample"]
            panel.verify(s, arm, "target", want)
            self.assertEqual(s["StagedBytes"], build.SCRATCH[arm])
            for key, bad in [
                ("StagedBytes", s["StagedBytes"] + 2),
                ("Arm", "?"),
                ("Trace", []),
                ("Calls", [113] * 6 + [114]),
                ("signature", dict(want, kv="drift")),
                ("CPU", []),
                ("ns", [1] * 6 + [0]),
            ]:
                with self.subTest(arm=arm, key=key), self.assertRaises(ValueError):
                    panel.verify(dict(s, **{key: bad}), arm, "target", want)
            with self.assertRaises(ValueError):
                panel.verify(s, arm, "short", want)

    def test_selection(self):
        def metric():
            return dict(ratio=1, wins=12, strata=dict.fromkeys(("first", "second", "before", "after"), 1))

        controls = dict(comparisons={a + "F": metric() for a in "RBD"})
        target = dict(
            arms={a: dict(staged_bytes=b, over100=0) for a, b in build.SCRATCH.items()},
            comparisons={
                a + "F": {k: metric() for k in ("total", "typical", "cpu", "maximum")} for a in "RBD"
            },
        )
        cells = dict(target=target, short=controls, dual=copy.deepcopy(controls))
        target["comparisons"]["RF"]["total"]["ratio"] = 0.98
        target["comparisons"]["DF"]["total"]["ratio"] = 0.999
        self.assertEqual(report.decision(cells)["preferred"], "D")
        target["comparisons"]["DF"]["total"]["strata"]["before"] = 1.031
        self.assertEqual(report.decision(cells)["preferred"], "B")
        controls["comparisons"]["BF"]["ratio"] = 1.051
        self.assertEqual(report.decision(cells)["preferred"], "R")
        self.assertFalse(report.decision(cells)["arms"]["R"]["speed"]["passed"])
        target["comparisons"]["RF"]["cpu"]["ratio"] = 1.021
        self.assertIsNone(report.decision(cells)["preferred"])


if __name__ == "__main__":
    unittest.main()
