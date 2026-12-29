# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from collections import Counter
import gzip
from itertools import groupby
import json
from statistics import median
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.row.values import diagnose, make, split, streams, sweep
    from order.residency.attention.row.waits import command


class ThreeHeadValues(unittest.TestCase):
    def test_native_export_guard(self):
        names = [make.MAIN, *("cmd/monolith/" + n for n in make.EXTRA)]
        files = {name: "source for " + name for name in names}
        expected = {name: make.shared.checksums(body) for name, body in files.items()}
        with patch.object(make, "load", return_value=expected):
            with patch.object(make, "standalone", return_value=files):
                self.assertEqual(make.shared.export.standalone("A"), files)
            for name in names:
                with (
                    self.subTest(name=name),
                    patch.object(make, "standalone", return_value={**files, name: "changed"}),
                ):
                    with self.assertRaisesRegex(ValueError, "standalone source drift"):
                        make.shared.export.standalone("A")
            for changed in ({make.MAIN: files[make.MAIN]}, {**files, "extra.go": ""}):
                with patch.object(make, "standalone", return_value=changed):
                    with self.assertRaisesRegex(ValueError, "standalone source drift"):
                        make.shared.export.standalone("A")

    def test_native_loopback(self):
        record = make.load(make.HERE, "http.json")
        original = make.shared.HERE / "live"
        previous = make.load(original, "result.json")["signatures"]
        build = make.load(make.HERE / "cli", "result.json")["build"]
        self.assertEqual(record["binary"], build["binary"])
        self.assertEqual(record["reference"], make.probe.sha(original / "result.json"))
        self.assertEqual(record["first_attempt"]["generation_requests"], 0)
        self.assertEqual(record["server_exit"], 0)
        self.assertEqual(record["tokens_per_prompt"], 8)
        self.assertEqual(record["token_id_hashes"], {k: previous[k][0] for k in "AB"})
        d = record["delta"]
        self.assertIn(record["paired_ticks"], range(1, 9))
        self.assertEqual(record["paired_ticks"] + d["monolith_ticks_total"], 16)
        self.assertEqual(d["monolith_generated_tokens_total"], 16)
        self.assertEqual(d["monolith_prefix_tokens_reused_total"], 2046)
        self.assertEqual(d["monolith_input_tokens_total"], 2)
        self.assertEqual(d["monolith_completed_total"], 2)
        self.assertEqual(d["monolith_released_total"], 2)
        stats = record["including_prime"]
        for key in ("submitted", "completed", "released"):
            self.assertEqual(stats[key], 3)
        for key in ("active", "admission_used", "kv_reserved_bytes"):
            self.assertEqual(stats[key], 0)
        self.assertEqual(stats["kernel_workers"], 4)
        self.assertEqual(stats["ticks"], 16 + d["monolith_ticks_total"])
        self.assertEqual(stats["generated_tokens"], 17)
        self.assertEqual(stats["prefix_tokens_reused"], 2046)

    def test_fixed_parent_memory(self):
        sizes = {
            # Float workspace, KV, median allocated bytes and allocation count.
            "dual": (1288304, 242221056, 7342048, 13),
            "target": (652400, 121110528, 3671472, 10),
            "short": (638464, 18350080, 3671024, 10),
        }
        for run in make.load(make.HERE, "result.json")["runs"].values():
            for result in run["by_reference"].values():
                for cell, (ws, kv, size, count) in sizes.items():
                    d = result["cells"][cell]
                    self.assertEqual((d["workspace_bytes"], d["kv_bytes"]), (ws, kv))
                    for stats in d["arms"].values():
                        self.assertEqual(stats["allocation_bytes"][1], size)
                        self.assertEqual(stats["allocation_counts"][1], count)
                        self.assertLessEqual(max(stats["allocation_bytes"]), size + 112)
                        self.assertLessEqual(max(stats["allocation_counts"]), count + 1)

    def test_native_quarters(self):
        data = diagnose.quarters(make.HERE)
        self.assertEqual(data, make.load(make.HERE, "quarters.json"))
        for mode, cells in data.items():
            saved = make.load(make.HERE / mode, "result.json")["cells"]
            for name in ("dual", "target"):
                for arm in "NA":
                    block = cells[name][arm]
                    self.assertEqual(block["count"], 7)
                    for part in ("fast", "slow", "all"):
                        obs = block[part]["means_ns"]
                        expected = saved[name][arm]["quarters"][part]["means_ns"]
                        for k in ("wall", "cpu"):
                            self.assertEqual(obs[k], expected[k])
                        if mode == "trace":
                            self.assertAlmostEqual(
                                sum(v for k, v in obs.items() if k not in ("cpu", "wall")), obs["wall"]
                            )
                        else:
                            phases = block[part]["phase_ns"]
                            self.assertAlmostEqual(sum(ps["last"] for ps in phases.values()), obs["body"])
                            self.assertAlmostEqual(
                                sum(ps["mean_job"] for ps in phases.values()), obs["mean_job"]
                            )

    def test_native_diagnostics(self):
        baseline = make.manifest(make.HERE / "forward")
        for mode in ("trace", "clocks"):
            directory = make.HERE / mode
            result = diagnose.score(directory, mode)
            self.assertEqual(result, make.load(directory, "result.json"))
            self.assertEqual(result["environment"]["all_replays"], 20)
            self.assertEqual(result["environment"]["binary"] == baseline["binary_sha256"], mode == "trace")
            for name, count in (("dual", 141), ("target", 113)):
                self.assertEqual(set(result["cells"][name]), {"N", "A"})
                for d in result["cells"][name].values():
                    if mode == "trace":
                        sched = d["scheduler"]
                        self.assertEqual(sched["steps"], 28)
                        self.assertEqual(sched["dispatches_per_step"], count)
                        self.assertAlmostEqual(
                            sum(d["workers"]["delay_ns"]),
                            sched["worker"]["mean_sum_ns_per_step"] * 28,
                            delta=0.01,
                        )
                        self.assertLessEqual(
                            d["layer"]["median_ns"]["wake_union"], d["layer"]["median_ns"]["wake_sum"]
                        )
                    else:
                        self.assertEqual(d["steps"], 28)
                        self.assertEqual(d["median_per_step"]["groups"], count)
                        self.assertEqual("attention" in d["phase_means"], name == "dual")
                        if name == "dual":
                            self.assertEqual(d["phase_means"]["attention"]["groups"], 28)

    def test_native_command(self):
        root = make.HERE / "cli"
        result = command.score(root)
        self.assertEqual(result, make.load(root, "result.json"))
        self.assertEqual(result["signature"], make.load(command.HERE / "cli-n", "result.json")["signature"])
        self.assertEqual(result["build"]["runtime"], make.load(make.HERE, "sources.json")[make.MAIN])

    def test_sustained_orders(self):
        runs = list(streams.schedule())
        self.assertEqual(len(runs), 69)
        self.assertEqual(sum(len(x["order"]) for x in runs), 114)
        self.assertEqual(Counter(x["arm"] for x in runs), {"A": 23, "N": 23, "Z": 23})
        for batch in (1, 2):
            for name in ("single", "dual"):
                orders = []
                for i in range(1, 7 if name == "dual" else 5):
                    mixed = [
                        r
                        for r in runs
                        if r["cell"] == name
                        and r["kind"] == "mixed"
                        and r["batch"] == batch
                        and r["pair"] == i
                    ]
                    self.assertEqual(len(set(x["order"] for x in mixed)), 1)
                    order = "".join(x["arm"] for x in mixed)
                    self.assertEqual(order, sweep.MIXED[i - 1][:: 1 if batch == 1 else -1])
                    orders.append(order)
                for key in ("Z", "N"):
                    self.assertEqual(sum(s.index(key) < s.index("A") for s in orders) * 2, len(orders))

    def test_sustained_receipts(self):
        root = make.HERE / "sustained"
        current = streams.score(root)
        self.assertEqual(current, make.load(root, "result.json"))
        total = current["total"]
        self.assertEqual((total["pulses"], total["streams"]), (69, 114))
        self.assertEqual(total["paired_ticks"] + total["ticks"], 114 * 64)
        self.assertEqual(len(current["high_water"]), 3)
        for a, b in current["by_reference"].items():
            for cell, d in b.items():
                count = 12 if cell == "dual" else 8
                self.assertEqual(set(d["arms"]), {"A", a})
                self.assertEqual(len(d["controls"]), 2 if cell == "dual" else 0)
                self.assertEqual(d["arms"]["A"], current["by_reference"]["N"][cell]["arms"]["A"])
                for x in d["arms"].values():
                    self.assertEqual(x["pulses"], count)
                    self.assertEqual(x["streams"] * 64, x["ticks"] + x["paired_ticks"])
                for metric in ("first", "eighth", "final", "after_eight", "release", "cpu", "gap", "maximum"):
                    c = d["comparisons"][metric]
                    self.assertEqual(len(c["passes"]), 2)
                    self.assertEqual(len(c["orders"]), 2)
                    self.assertGreater(c["ratio"], 0)
                    self.assertLessEqual(c["wins"], count)

    def test_same_observations(self):
        split_result = split.score(make.HERE)
        self.assertEqual(split_result, make.load(make.HERE, "split.json"))
        for r in split_result.values():
            groups = r["dual"]
            self.assertEqual(groups["ZN"]["net_ns"] + groups["NA"]["net_ns"], groups["ZA"]["net_ns"])
            for entry in groups.values():
                for k in ("first", "following_six", "whole"):
                    self.assertEqual(entry[k]["pairs"], 24)
                    lo, hi = entry[k]["leave_one_out"]["median"]
                    self.assertLessEqual(lo, entry[k]["all"]["median"])
                    self.assertLessEqual(entry[k]["all"]["median"], hi)

    def test_schedule(self):
        for order in sweep.ORDERS:
            other = "reverse" if order == "forward" else "forward"
            counts = Counter()
            for batch, cell in sweep.one.cells("ZN"):
                slots = {}
                for index, group in groupby(sweep.schedule(order, batch, cell), lambda v: v[0]):
                    slots[index] = "".join(x[1] for x in group)
                reverse = [(i, name) for i, arms in slots.items() for name in arms[::-1]]
                self.assertEqual(reverse, list(sweep.schedule(other, batch, cell)))
                self.assertEqual(set(slots.pop(0)), set("ZNA"))
                if not batch:
                    self.assertFalse(slots)
                    continue
                if cell == "dual":
                    counts.update(slots.values())
                else:
                    self.assertEqual(len(slots), 4)
                for k in "ZN":
                    projected = ["".join(a for a in v if a in (k, "A")) for v in slots.values()]
                    count = 6 if cell == "dual" else 2
                    self.assertEqual(projected.count(k + "A"), count)
                    self.assertEqual(projected.count("A" + k), count)
                    self.assertEqual(projected.count(k + k), 2 if cell == "dual" else 0)
                    self.assertEqual(projected.count("AA"), 2 if cell == "dual" else 0)
                    self.assertTrue(all(len(item) == 2 for item in projected))
            self.assertEqual(counts, {**dict.fromkeys(sweep.MIXED, 4), "ZZNN": 2, "NNZZ": 2, "AA": 4})

    def test_sources(self):
        # The gofmt and git export checks run separately on the pinned checkout.
        original = make.load(make.shared.HERE, "verified-compact.json")
        with self.assertRaises(ValueError):
            make.runtime("a different N source")
        with self.assertRaises(ValueError):
            make.compact_control("source missing prefillSelected")
        witness = make.load(make.HERE, "switch.json")
        self.assertEqual(witness["order"], "ZNAANZ")
        self.assertEqual(witness["cells"], make.load(make.shared.HERE, "switch.json")["cells"])
        self.assertEqual(witness["dual_native_calls_per_replay"], {"Z": 0, "N": 0, "A": 103488})
        self.assertEqual(witness["single_native_calls_per_replay"], 0)
        hashes = make.load(make.HERE, "sources.json")
        for file in make.EXTRA:
            self.assertEqual(hashes["cmd/monolith/" + file], make.probe.sha(make.HERE / (file + ".txt")))
        for order in sweep.ORDERS:
            record = make.manifest(make.HERE / order)
            self.assertEqual(record["binary_sha256"], witness["binary"])
            self.assertEqual(record["diagnostic"]["runtime"], original["N"]["runtime"])
            self.assertEqual(record["diagnostic"]["compiled"], hashes[make.MAIN])

    def test_decisions(self):
        scored = sweep.score(make.HERE)
        self.assertEqual(scored, make.load(make.HERE, "result.json"))
        for order, run in scored["runs"].items():
            env = run["environment"]
            self.assertEqual((env["all_replays"], env["replays"], len(env["readiness"])), (171, 162, 9))
            self.assertEqual(env["initial_swapouts"], env["final_swapouts"])
            with gzip.open(make.HERE / order / "journal.jsonl.gz", "rt") as f:
                records = [
                    r for r in map(json.loads, f) if r["event"] == "sample" and r["batch"] and r["pair"]
                ]
            groups = {}
            for r in records:
                key = r["cell"], r["batch"], r["pair"]
                groups.setdefault(key, []).append(r)
            for ref, result in run["by_reference"].items():
                self.assertEqual(len(result["checks"]), 11)
                self.assertEqual(result["passed"], all(result["checks"].values()))
                for name, cell in result["cells"].items():
                    totals = []
                    for (c, _, _), rows in groups.items():
                        if c == name and len(rows) == 3:
                            ns = {r["arm"]: sum(r["sample"]["ns"]) for r in rows}
                            totals.append(ns["A"] / ns[ref])
                    self.assertEqual(len(totals), 24 if name == "dual" else 8)
                    ratio = cell["ratios"]["total"]
                    self.assertEqual(ratio["wins"], sum(t < 1 for t in totals))
                    self.assertAlmostEqual(ratio["ratio"], median(totals), places=14)
                    self.assertEqual(set(cell["arms"]), {ref, "A"})
                    for by_arm in cell["passes"].values():
                        self.assertEqual(set(by_arm), {ref, "A"})
                    for val in cell["arms"].values():
                        self.assertEqual(val["steps"], len(totals) * 7)
            self.assertEqual(run["passed"], all(v["passed"] for v in run["by_reference"].values()))
        self.assertEqual(scored["passed"], all(run["passed"] for run in scored["runs"].values()))

    def test_projected_guards(self):
        # A fault in the third arm must block the full decision even if it is
        # absent from the projected pairs. Do not lose the readiness gate.
        data, env = sweep.read(make.HERE / "forward", "forward")
        event = next(r for r in data["dual"] if r["arm"] == "N")
        event["sample"]["IO"][0][0] = 1
        env["readiness"][0]["io"][0] = 1
        changed = sweep.compare(data, env, "Z")
        self.assertFalse(changed["checks"]["io"])
        self.assertFalse(changed["checks"]["readiness_io"])
        self.assertFalse(changed["passed"])
        self.assertGreaterEqual(changed["io"]["N"][0], 1)
        with self.assertRaises(ValueError):
            sweep.read(make.HERE / "forward", "reverse")
        with self.assertRaises(ValueError):
            sweep.compare(data, env, "A")
