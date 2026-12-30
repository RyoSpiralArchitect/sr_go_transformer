# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import copy
import gzip
import hashlib
import io
from collections import Counter
import itertools
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.row.waits import (
        archive,
        clients,
        command,
        direct,
        headroom,
        impact,
        long_stream,
        matched,
        observe,
        occupancy,
        one,
        overlap,
        paired_trace,
        private,
        report,
        scheduler,
        service,
        shared,
        stage,
        stream,
        tails,
        verify,
    )


class DualWaits(unittest.TestCase):
    def test_orders(self):
        for mode, count in (("T", 200), ("R", 40), ("G", 80)):
            samples = [v for b, c in observe.cells(mode) for v in observe.schedule(mode, b, c)]
            self.assertEqual(len(samples), count)
        orders = []
        for b in (1, 2):
            rows = list(observe.schedule("T", b, "dual"))
            for k in range(1, 13):
                orders.append(tuple(a for kind, i, a in rows if i == k and kind == "mixed"))
        self.assertCountEqual(orders, itertools.permutations(stage.ARMS))
        for arm in stage.ARMS:
            for cell, expected in (("short", 225), ("target", 113), ("dual", 141 if arm in "PC" else 225)):
                s = observe.shapes(arm, cell, 0)
                self.assertEqual(len(s), expected)
                base = observe.shapes("Z", cell, 0)
                self.assertEqual(sum(v[2] for v in s), sum(v[2] for v in base))

    def test_group_clocks(self):
        # The first entrant can finish last. The last job may start after a
        # different job finishes, and the same goroutine may take both.
        row = [4, 200000, 8, 52, 1, 6, 40, 2, 2, 9, 12, 1, 3, 14, 30, 1, 4, 10, 31, 0]
        counts = dict(zip(archive.COLUMNS, archive.wave(row)))
        self.assertEqual([counts[k] for k in archive.PATH], [1, 5, 34, 12])
        self.assertEqual((counts["repeat"], counts["late"], counts["finish2"]), (1, 0, 1))
        self.assertEqual(counts["spread"], 8)
        self.assertNotEqual(counts["span"], counts["lag"] + counts["work"] + counts["tail"])

    def test_trace_states(self):
        # Synthetic parsed Go transitions with a real wake, a preemption,
        # a worker that was still running and a separate shutdown wait.
        run, parallel = scheduler.RUN, scheduler.PARALLEL
        events = []

        def push(target, change, reason="", stack="", g=5, p=0):
            events.append((p, g, 100 * len(events), target, change, reason, stack))

        for w in range(1, 5):
            push(w, "NotExist->Runnable", stack=".newKernelExecutor " + run)
        push(1, "Running->Waiting", "chan receive", run, g=1)
        push(-1, "Begin")
        push(1, "Waiting->Runnable", stack=parallel + "runtime.chansend1 ")
        push(-1, "p_active", p=1)
        push(1, "Runnable->Running", g=1, p=1)
        push(1, "Running->Runnable", stack=run, g=1)
        push(1, "Runnable->Running", g=1)
        push(5, "Running->Waiting", "sync", parallel + "(*WaitGroup).Wait ")
        push(5, "Waiting->Runnable", stack=run, g=2)
        push(5, "Runnable->Running")
        push(-1, "End")
        for _ in range(27):
            push(-1, "Begin")
            push(-1, "End")
        push(5, "Running->Waiting", "sync", "(*kernelExecutor).close ")
        push(5, "Waiting->Runnable", stack=run + "(*WaitGroup).Done ", g=1)
        push(5, "Runnable->Running")
        self.assertEqual(
            scheduler.reduce_trace(events, 1),
            [dict(wake=[[0, 200, 0, 1]], join=[[1, 100, 100]], preempt=[[0, 100]])],
        )
        with self.assertRaises(ValueError):
            scheduler.reduce_trace(events[:4] + events[5:], 1)
        with self.assertRaises(ValueError):
            scheduler.reduce_trace(events, 2)

    def test_wait_overlap(self):
        # Workers 1 and 2 wake together for part of the interval. From
        # 7 to 8, a runnable worker overlaps a preempted worker.
        events = []
        run, parallel = scheduler.RUN, scheduler.PARALLEL

        def emit(t, target, action, reason="", stack="", source=5, p=0):
            events.append((p, source, t, target, action, reason, stack))

        for p in range(4):
            emit(0, -1, "processor", "Undetermined->" + ("Idle" if p == 3 else "Running"), p=p)
        for g in range(1, 5):
            emit(0, g, "NotExist->Runnable", stack=".newKernelExecutor " + run)
            emit(0, g, "Runnable->Running", source=g)
            emit(0, g, "Running->Waiting", "chan receive", run, g)
        emit(1, -1, "Begin")
        for t, g in ((2, 1), (3, 2)):
            emit(t, g, "Waiting->Runnable", stack=parallel + "runtime.chansend1 ")
        emit(4, 5, "Running->Waiting", "chan receive", parallel)
        emit(4, 5, "Waiting->Waiting")
        emit(4, 2, "Runnable->Runnable")
        emit(5, 1, "Runnable->Running", source=1)
        emit(7, 1, "Running->Runnable", stack=run, source=1)
        emit(7, -1, "processor", "Idle->Running", p=3)
        emit(8, 2, "Runnable->Running", source=2, p=3)
        emit(9, 1, "Runnable->Running", source=1)
        emit(10, 2, "Running->Waiting", "chan receive", run, 2)
        emit(11, 5, "Waiting->Runnable", stack=run, source=1)
        emit(11, 5, "Runnable->Runnable")
        emit(11, 1, "Running->Waiting", "chan receive", run, 1)
        emit(12, 5, "Runnable->Running")
        emit(13, -1, "End")
        for _ in range(27):
            emit(13, -1, "Begin")
            emit(13, -1, "End")
        totals = []
        self.assertEqual(list(overlap.integrate(events, totals)), events)
        frame = dict(wake=[[0, 3, 1, 0], [1, 5, 0, 1]], join=[[0, 7, 1]])
        d = overlap.check(totals[0], frame, 12)
        self.assertEqual([d[k] for k in overlap.COUNTS], [1, 0, 1])
        self.assertEqual([d[k] for k in ("local_delay", "until_active", "after_active")], [3, 4, 1])
        self.assertEqual(
            [d[k] for k in ("wake_sum", "wake_union", "wake_and_wait", "wake_and_wait_idle")], [8, 6, 4, 3]
        )
        self.assertEqual(
            [d[k] for k in ("no_worker_wake", "no_worker_wake_idle", "no_worker_preempt")], [2, 1, 0]
        )
        self.assertEqual([d[k] for k in ("one", "two", "three", "four")], [4, 1, 0, 0])
        head = copy.deepcopy(frame)
        head["wake"].extend([[0, 9, 0, 1]] * 4)
        head["join"].append([0, 9, 1])
        self.assertEqual(overlap.check(totals[0], head, 12), d)
        head["wake"][1][1] += 1
        with self.assertRaises(ValueError):
            overlap.check(totals[0], head, 12)
        frame["join"][0][1] += 1
        with self.assertRaises(ValueError):
            overlap.check(totals[0], frame, 12)
        frame["join"][0][1] -= 1
        bad = list(totals[0])
        bad[overlap.COLUMNS.index("wake_union")] = 9
        with self.assertRaises(ValueError):
            overlap.check(bad, frame, 12)
        with self.assertRaises(ValueError):
            list(overlap.integrate(events[:-1], []))

    def test_overlap_archive(self):
        actual = overlap.score()
        self.assertEqual(actual, json.loads((report.HERE / "overlap/result.json").read_bytes()))
        for key in ("R", "V", "K"):
            for arm in actual[key]["arms"].values():
                self.assertEqual(arm["steps"], 28)
                self.assertLessEqual(arm["mean_ns"]["wake_union"], arm["mean_ns"]["wake_sum"])

    def test_disjoint_waits(self):
        counts = dict(
            four=1,
            three=5,
            two=3,
            one=2,
            no_worker=6,
            wake_with_three=2,
            wake_with_two=1,
            wake_with_one=1,
            no_worker_wake=2,
            no_worker_preempt=3,
            wake_and_wait=6,
            owner_ready=2,
            wait=17,
            layer=20,
        )
        parts = occupancy.partition(counts, 24, 90)
        self.assertEqual(
            parts,
            dict(
                wall=24,
                cpu=90,
                four=1,
                three=3,
                two=2,
                one=1,
                wake_with_running=4,
                wake_alone=2,
                preempt_alone=3,
                no_worker_other=1,
                owner_ready=2,
                other_in_layers=1,
                outside=4,
            ),
        )
        for field in ("wake_and_wait", "no_worker", "no_worker_preempt", "owner_ready"):
            with self.assertRaises(ValueError):
                occupancy.partition({**counts, field: counts[field] + 2}, 24, 90)
        with self.assertRaises(ValueError):
            occupancy.partition(counts, 19, 90)

    def check_time_totals(self, group, expected):
        self.assertEqual(group["count"], 7)
        for quartile in ("fast", "slow", "all"):
            duration = group[quartile]["means_ns"].copy()
            total = expected[quartile]["means_ns"]
            for name in ("wall", "cpu"):
                self.assertEqual(duration.pop(name), total[name])
            self.assertAlmostEqual(sum(duration.values()) / total["wall"], 1)
            self.assertGreaterEqual(min(duration.values()), 0)

    def check_phase_totals(self, group, expected):
        self.assertEqual(group["count"], expected["count"])
        for quartile in ("fast", "slow", "all"):
            phases = group[quartile]["phase_ns"]
            values = group[quartile]["means_ns"].copy()
            avg = values.pop("mean_job")
            self.assertEqual(values, expected[quartile]["means_ns"])
            self.assertAlmostEqual(sum(q["mean_job"] for q in phases.values()) / avg, 1)
            self.assertAlmostEqual(sum(q["last"] for q in phases.values()) / values["body"], 1)

    def test_clock_phases(self):
        data = occupancy.job_quarters(tails.mixed("X"), 14)
        expected = json.loads((report.HERE / "tails.json").read_bytes())["X"]
        self.assertEqual(data.keys(), expected.keys())
        for arm, part in data.items():
            self.check_phase_totals(part, expected[arm])
        with self.assertRaises(ValueError):
            occupancy.job_quarters(tails.mixed("X"), 13)

    def test_completion_layers(self):
        actual = occupancy.earlier()
        self.assertEqual(set(actual), set("ZQPS"))
        rates = json.loads((report.HERE / "tails.json").read_bytes())["K"]
        checks = json.loads((report.HERE / "overlap/result.json").read_bytes())["K"]["arms"]
        for arm, group in actual.items():
            self.check_time_totals(group, rates[arm])
            m = group["all"]["means_ns"]
            q = checks[arm]["mean_ns"]
            self.assertAlmostEqual(m["wake_alone"] + m["wake_with_running"], q["wake_and_wait"])
            self.assertEqual(m["four"], q["four"])
            self.assertEqual(m["owner_ready"], q["owner_ready"])

    def test_no_extra_completions(self):
        frame = dict(wake=[[2, 50, 0, 1]], join=[[1, 12, 5]] * 142, preempt=[])
        report.validate_frame(frame, "P", "dual", 0)
        with self.assertRaises(ValueError):
            report.validate_frame(frame, "C", "dual", 0)

    def test_clocks_reject_tampering(self):
        _, data = report.read("G")
        first = data[0]
        cols = first["path"][0]["Q"]
        cols[archive.COLUMNS.index("entry")] += 1
        with self.assertRaises(ValueError):
            archive.validate_paths(first["path"], "Z", "dual", first["sample"]["ns"])

    def test_dispatcher_timeline(self):
        frame = dict(
            wake=[[0, 55, 1, 0], [1, 60, 0, 1]], join=[[0, 60, 12], [2, 15, 3]], preempt=[[4, 2], [0, 10]]
        )
        row = dict(cell="dual", arm="Z", sample=dict(ns=[100]), events=[frame])
        states = report.scheduler([row])["owner_mean_ns"]
        self.assertEqual(states, dict(wall=100, completion_wait=75, runnable=15, preempted=2, other=8))
        row["sample"]["ns"] = [91]
        with self.assertRaises(ValueError):
            report.scheduler([row])

    def test_workspace_and_bounds(self):
        data = json.loads((report.HERE / "verified.json").read_bytes())
        self.assertEqual(list(data), "Z W P C".split())
        for arm, record in data.items():
            self.assertEqual(record["dual"], data["Z"]["dual"])
            self.assertEqual(record["single"], data["Z"]["single"])
            self.assertEqual(len(record["dual"]), 8)
            self.assertEqual(record["dual"][1].split()[5:], record["dual"][-1].split()[5:])
            for k, heap in (
                ("workspace", 19072),
                ("executor", {"Z": 128, "W": 144, "P": 128, "C": 160}[arm]),
            ):
                layout = record["layout"][k]
                self.assertEqual(layout["heap"], heap)
                self.assertEqual(len(layout["rounds"]), 10)
                for i, r in enumerate(layout["rounds"]):
                    n = 128 if i % 2 else 0
                    self.assertEqual((r["Objects"], r["Bytes"], r["Mallocs"]), (n, n * heap, n))
            self.assertEqual(record["layout"]["workspace"]["size"], 18848)

    def test_readiness(self):
        base = json.loads((report.HERE / "result.json").read_bytes())["T"]
        self.assertEqual(base["io"], [11, 0])
        self.assertIsNone(base["selected"])
        self.assertFalse(any(r["cell"] == "dual" for r in base["io_events"]))
        self.assertEqual(sum(r["major"] for r in base["io_events"] if r["kind"] == "warm"), 8)
        self.assertEqual(list(observe.cells("H"))[3:], list(observe.cells("T")))
        for batch, cell in observe.cells("T"):
            self.assertEqual(
                list(observe.schedule("H", batch, cell)), list(observe.schedule("T", batch, cell))
            )
        h = report.ordinary(key="H")
        self.assertEqual(h, json.loads((report.HERE / "readiness.json").read_bytes()))
        self.assertEqual(h["environment"]["binary"], base["environment"]["binary"])
        self.assertEqual(h["environment"]["replays"], 212)

    def test_incomplete(self):
        stop = headroom.interrupted()
        self.assertEqual(stop, json.loads((report.HERE / "interrupted/result.json").read_bytes()))
        self.assertEqual(stop["replays"], 90)
        self.assertEqual(stop["verified_parents"], 5)
        self.assertEqual(stop["final_swapouts"] - stop["initial_swapouts"], 35836)
        self.assertGreater(stop["longest_ns"], stop["longest_cpu_ns"])
        self.assertEqual(
            (report.HERE / "interrupted/J.json").read_bytes(), (report.HERE / "J/J.json").read_bytes()
        )
        rows = list(map(json.loads, (report.HERE / "J/settle.jsonl").read_text().splitlines()))[-13:]
        self.assertTrue(headroom.quiet(rows))
        rows[-1]["load_one"] = 10.1
        self.assertFalse(headroom.quiet(rows))

    def test_pair_handoff(self):
        verified = json.loads((report.HERE / "verified-handoff.json").read_bytes())
        verify.compare(verified)
        self.assertEqual(verified["Z"], json.loads((report.HERE / "verified.json").read_bytes())["Z"])
        self.assertEqual(verified["D"]["layout"]["executor"]["heap"], 128)
        self.assertEqual(verified["E"]["layout"]["executor"]["heap"], 160)
        actual = report.handoff()
        self.assertEqual(actual, json.loads((report.HERE / "handoff.json").read_bytes()))
        self.assertEqual(actual["J"]["environment"]["binary"], actual["V"]["environment"]["binary"])
        self.assertEqual(sum(r["environment"]["replays"] for r in actual.values()), 332)
        for key in ("U", "V", "J"):
            for b, c in observe.cells(key):
                for _, _, arm in observe.schedule(key, b, c):
                    for step in (0, 6):
                        s = observe.shapes(arm, c, step)
                        ref = observe.shapes("Z", c, step)
                        self.assertEqual(sum(x[2] for x in s), sum(x[2] for x in ref))
                        if arm in "DE" and c == "dual":
                            self.assertEqual(len(s), 113)
        for arm in "ZPDE":
            self.assertEqual(
                actual["U"]["cells"]["dual"][arm]["median_per_step"]["groups"],
                actual["V"]["cells"]["dual"][arm]["dispatches_per_step"],
            )

    def test_direct_and_engine(self):
        arm = stream.policy(2)
        data = direct.score(report.HERE / "direct", arm)
        self.assertEqual(data, json.loads((report.HERE / "direct/result.json").read_bytes()))
        self.assertEqual(data["environment"]["replays"], 108)
        self.assertEqual([stream.policy(i) for i in range(1, 5)], ["Z", arm, arm, "Z"])
        live = stream.score(report.HERE / "live")
        self.assertEqual(live, json.loads((report.HERE / "live/result.json").read_bytes()))
        for block in live["blocks"]:
            self.assertEqual(block["measured"]["1"]["pulses"], 4)
            self.assertEqual(block["measured"]["2"]["pulses"], 8)
            # Two single warmups precede the first dual request. The
            # workspace retains its larger capacity for the rest of the block.
            self.assertEqual(block["workspace_bytes"], [8394240, 8907264])
            self.assertEqual(block["workspace_by_pulse"], [8394240] * 2 + [8907264] * 13)
            self.assertEqual(block["kv_bytes"], [224 << 20])
            self.assertEqual(block["streams"], 24)
            for m in block["measured"].values():
                self.assertEqual(m["cpu_per_wall"], sum(m["cpu_io"][:2]) / m["elapsed_sum_ns"])
        for v in live["measured"].values():
            self.assertEqual(v["1"]["paired_ticks"], 0)
            self.assertGreater(v["2"]["paired_ticks"], 0)
            self.assertEqual(v["1"]["pulses"], 8)
            self.assertEqual(v["2"]["pulses"], 16)

    def test_placement(self):
        for arm, count in zip("ZQPS", (225, 169, 141, 141)):
            for cell in ("short", "target", "dual"):
                for step in (0, 6):
                    base = observe.shapes("Z", cell, step)
                    shapes = observe.shapes(arm, cell, step)
                    self.assertEqual(len(shapes), count if cell == "dual" else len(base))
                    self.assertEqual(sum(row[2] for row in shapes), sum(row[2] for row in base))
        r = json.loads((report.HERE / "verified-ladder.json").read_bytes())
        verify.compare(r)
        self.assertEqual(set(r), set("ZQPS"))
        for arm in "QS":
            self.assertEqual(r[arm]["layout"]["executor"]["heap"], 128)
        self.assertEqual([r[a]["layout"]["executor"]["size"] for a in "ZS"], [120, 128])
        for a in "ZS":
            self.assertEqual(r[a]["layout"]["workspace"]["size"], 18848)
            self.assertEqual(r[a]["layout"]["workspace"]["heap"], 19072)
        for key in ("X", "Y"):
            actual = report.diagnostics(key) if key == "X" else report.ordinary(key=key)
            self.assertEqual(actual, json.loads((report.HERE / key / "result.json").read_bytes()))
            self.assertEqual(actual["environment"]["replays"], 80 if key == "X" else 212)
            self.assertIn("one_minute_load", actual["environment"])
        env, raw = report.read("X")
        for record in raw:
            for i, parts in enumerate(record["path"]):
                sums = dict(zip(archive.COLUMNS, map(sum, zip(*parts.values()))))
                self.assertLessEqual(
                    sums["span"] + sum(record["gaps"][i].values()), record["sample"]["ns"][i]
                )
        item = raw[0]
        item["gaps"][0]["down"] = item["sample"]["ns"][0]
        with self.assertRaises(ValueError):
            archive.validate_gaps(item)
        item["gaps"][0]["down"] = -1
        with self.assertRaises(ValueError):
            archive.validate_gaps(item)

    def test_selected_confirmation(self):
        chosen = report.ordinary(key="Y")
        self.assertEqual(chosen["selected"], "S")
        self.assertTrue(all(chosen["checks"]["S"]["checks"].values()))
        self.assertFalse(chosen["checks"]["Q"]["passed"])
        self.assertEqual(
            [list(direct.schedule(0, cell, "S")) for cell in direct.panel.CELLS],
            [[(0, a) for a in order] for order in ["ZS", "SZ", "ZS"]],
        )
        self.assertEqual(direct.passes("S"), (0, 1, 2))
        self.assertEqual(direct.passes("P"), (1, 2))
        for invalid in ("Q", "Z", "C", "T", "", "PZ"):
            with self.assertRaises(ValueError):
                direct.trial(invalid)
        folder = report.HERE / "confirm"
        actual = direct.score(folder, "S")
        self.assertEqual(actual, json.loads((folder / "result.json").read_bytes()))
        self.assertEqual(actual["environment"]["all_replays"], 114)
        self.assertEqual(actual["environment"]["replays"], 108)
        self.assertEqual(actual["screened"], True)
        self.assertEqual(actual["passed"], all(actual["checks"].values()))
        layout = json.loads((folder / "layout.json").read_bytes())
        self.assertEqual(
            layout["binaries"], {a: r["binary_sha256"] for a, r in direct.manifest(folder, "S").items()}
        )
        original = json.loads((report.HERE / "direct/layout.json").read_bytes())
        self.assertEqual(set(layout["symbols"]), set(original["symbols"]))
        for key, row in layout["symbols"].items():
            self.assertEqual(row["Z"], original["symbols"][key]["Z"])

    def test_placement_trace(self):
        x = report.diagnostics("K")
        self.assertEqual(x, json.loads((report.HERE / "K/result.json").read_bytes()))
        self.assertEqual(x["environment"]["binary"], report.ordinary(key="Y")["environment"]["binary"])
        self.assertEqual(x["environment"]["forwards"], 280)
        for arm, count in zip("ZQPS", (225, 169, 141, 141)):
            for cell in ("dual", "target"):
                obs = x["cells"][cell][arm]
                self.assertEqual(obs["steps"], 28)
                self.assertEqual(obs["dispatches_per_step"], count if cell == "dual" else 113)
                for role in ("worker", "owner"):
                    self.assertLessEqual(obs[role]["per_step"], 4 * obs["dispatches_per_step"])
                t = obs["owner_mean_ns"]
                self.assertAlmostEqual(sum(v for k, v in t.items() if k != "wall"), t["wall"], places=5)

    def test_matched_streams(self):
        folder = report.HERE / "L"
        observed = matched.score(folder)
        self.assertEqual(observed, json.loads((folder / "result.json").read_bytes()))
        self.assertEqual(observed["total"]["pulses"], 160)
        self.assertEqual(observed["total"]["streams"], 280)
        self.assertEqual(observed["total"]["paired_ticks"] + observed["total"]["ticks"], 2240)
        self.assertEqual(len(observed["cells"]["dual"]["controls"]), 8)
        self.assertEqual(len(observed["cells"]["target"]["controls"]), 0)
        for arm in "ZQPS":
            self.assertEqual(observed["cells"]["dual"]["arms"][arm]["pulses"], 24)
            self.assertEqual(observed["cells"]["target"]["arms"][arm]["pulses"], 8)
            orders = [r["order"] for r in matched.schedule() if r["arm"] == arm and r["kind"] == "mixed"]
            self.assertCountEqual(orders, ["A", "B"] * 4 + ["AB", "BA"] * 12)
        builds = matched.manifest(folder)
        self.assertEqual(
            builds["diagnostic"]["decoder"],
            json.loads((report.HERE / "Y/Y.json").read_bytes())["diagnostic"]["runtime"],
        )

    def test_stream_ratios(self):
        cases = [(1, {"Z": {"ns": 4}, "S": {"ns": 3}}), (2, {"S": {"ns": 8}, "Z": {"ns": 4}})]
        r = matched.comparison(cases, "SZ")["ns"]
        self.assertEqual(r, dict(ratio=1.375, wins=1, passes=[0.75, 2], orders=[2, 0.75]))
        with self.assertRaises(ValueError):
            matched.comparison(cases[:1], "SZ")
        events = [{"Received": [10, 20, 30]}, {"Received": [11, 12, 100]}]
        self.assertEqual(
            matched.quantities(dict(streams=events, ns=110, cpu_io=[20, 25, 0, 0])),
            dict(first=11, maximum=88, gap=10, release=110, cpu=45),
        )

    def test_command_s(self):
        folder = report.HERE / "cli-s"
        s = command.score(folder)
        self.assertEqual(s, json.loads((folder / "result.json").read_bytes()))
        self.assertEqual(s["build"]["arm"], "S")
        prev = command.score(report.HERE / "cli")
        for key in ("first", "signature"):
            self.assertEqual(s[key], prev[key])
        self.assertNotEqual(s["build"]["runtime"], prev["build"]["runtime"])
        with self.assertRaises(ValueError):
            command.arm_for("Q")

    def test_slow_steps(self):
        actual = tails.score()
        self.assertEqual(actual, json.loads((report.HERE / "tails.json").read_bytes()))
        for key, width in (("K", 7), ("X", 14), ("Y", 42), ("confirm", 42)):
            arms = actual[key]
            self.assertEqual(set(arms), set("ZS" if key == "confirm" else "ZQPS"))
            for v in arms.values():
                self.assertEqual(v["count"], width)
                self.assertLessEqual(v["fast"]["means_ns"]["wall"], v["slow"]["means_ns"]["wall"])
                for side in ("fast", "slow", "all"):
                    m = v[side]["means_ns"]
                    self.assertGreater(v[side]["cpu_per_wall"], 0)
                    if key == "K":
                        self.assertAlmostEqual(
                            m["wall"],
                            m["completion_wait"] + m["runnable"] + m["preempted"] + m["other"],
                            places=5,
                        )
                    if key == "X":
                        self.assertAlmostEqual(
                            m["wall"], m["outside"] + sum(m[k] for k in archive.PATH), places=5
                        )
            if key in ("Y", "confirm"):
                run = json.loads((report.HERE / key / "result.json").read_bytes())
                for a, v in arms.items():
                    expected = run["cells"]["dual"]["arms"][a]
                    self.assertEqual(round(v["all"]["means_ns"]["wall"] * 168), expected["wall_ns"])
                    self.assertEqual(round(v["all"]["means_ns"]["cpu"] * 168), expected["cpu_ns"])
        with self.assertRaises(ValueError):
            tails.describe([dict(wall=1, cpu=3)] * 3)

    def test_private_orders(self):
        folder = report.HERE / "private"
        data = private.score(folder)
        self.assertEqual(data, json.loads((folder / "result.json").read_bytes()))
        self.assertEqual(data["passed"], all(r["passed"] for r in data["runs"].values()))
        self.assertEqual(len(data["runs"]), 2)
        for order, run in data["runs"].items():
            self.assertIn(order, ("ZS", "SZ"))
            self.assertEqual(run["environment"]["load_order"], order)
            self.assertEqual(run["environment"]["all_replays"], 114)
            self.assertEqual(run["passed"], all(run["checks"].values()))
            arms = run["cells"]["dual"]["arms"]
            self.assertEqual([arms[a]["allocation_bytes"][1] for a in "ZS"], [7342048, 7342048])
            with self.assertRaises(ValueError):
                direct.score(folder / order, "S", heap_order=order[::-1])
            with self.assertRaises(ValueError):
                direct.score(folder / order, "S")
        with self.assertRaises(ValueError):
            direct.score(folder / "ZS", "P", heap_order="ZS")

    def test_stopped_compact_load(self):
        stopped = headroom.stopped_load()
        self.assertEqual(stopped, json.loads((report.HERE / "admission/result.json").read_bytes()))
        self.assertEqual((stopped["swapout_delta"], stopped["replays"]), (70824, 0))
        logs = [
            {"event": "before", "offset": 0, "memory": {"free_percent": 63}},
            {"event": "hold", "offset": 15_000_000_000, "memory": {"free_percent": 53}},
            {"event": "hold", "offset": 30_000_000_000, "memory": {"free_percent": 64}},
        ]
        with self.assertRaises(ValueError):
            headroom.admission(report.HERE / "admission", logs)
        logs[1]["memory"]["free_percent"] = 60
        headroom.admission(report.HERE / "admission", logs)
        with self.assertRaises(ValueError):
            headroom.admission(report.HERE / "admission", logs[:-1])

    def test_second_stopped_load(self):
        folder = report.HERE / "second-admission"
        result = headroom.stopped_load(folder, second=True)
        self.assertEqual(result, json.loads((folder / "result.json").read_bytes()))
        self.assertEqual((result["replays"], result["swapout_delta"]), (0, 272952))
        self.assertEqual(result["free_mib"], [4417, 290])
        self.assertEqual(private.manifests(folder, "ZN"), private.manifests(report.HERE / "admission", "ZN"))
        with self.assertRaises(ValueError):
            headroom.stopped_load(folder)

    def test_rotating_straggler(self):
        events = [{"wake": [[i, 7 if i == slow else 1, 0, 0] for i in range(4)]} for slow in range(4)]
        result = paired_trace.worker_distribution([{"events": events}])
        self.assertEqual(result["delay_ns"], [10] * 4)
        self.assertEqual(result["share"], [0.25] * 4)
        self.assertEqual(result["most_affected"], [1] * 4)
        self.assertEqual(result["median_max_share"], 0.7)
        with self.assertRaises(ValueError):
            paired_trace.worker_distribution([{"events": [{"wake": []}]}])

    def test_compact_layout(self):
        data = json.loads((report.HERE / "verified-compact.json").read_bytes())
        verify.compare(data)
        self.assertEqual(list(data), ["Z", "N"])
        self.assertEqual(data["Z"], json.loads((report.HERE / "verified.json").read_bytes())["Z"])
        self.assertNotEqual(data["N"]["runtime"], data["Z"]["runtime"])
        self.assertEqual(data["N"]["layout"]["executor"]["size"], 120)
        self.assertEqual(data["N"]["layout"]["workspace"]["size"], 18848)
        for field in ("size", "heap"):
            bad = copy.deepcopy(data)
            bad["N"]["layout"]["executor"][field] += 8
            with self.assertRaises(ValueError):
                verify.compare(bad)
        for step in range(7):
            for cell in ("dual", "target", "short"):
                self.assertEqual(observe.shapes("N", cell, step), observe.shapes("S", cell, step))
        with self.assertRaises(ValueError):
            direct.setup(report.HERE, "N", None)
        with self.assertRaises(ValueError):
            direct.setup(report.HERE, "N", "SZ")

    def test_callback_and_code_footprints(self):
        data = json.loads((report.HERE / "verified-compact.json").read_bytes())
        probe = json.loads((report.HERE / "callbacks.json").read_bytes())
        self.assertEqual(probe["runtime"], data["N"]["runtime"])
        self.assertEqual(
            probe["rounds"],
            [[i, m, m.bit_count(), m.bit_count() * 16] for i in range(3) for m in (0, 1, 2, 3, 0)],
        )
        layout = json.loads((report.HERE / "layout.json").read_bytes())
        different = {
            k
            for k, values in layout["symbols"].items()
            if values["Z"]["mnemonic_sha256"] != values["N"]["mnemonic_sha256"]
        }
        self.assertEqual(
            different, {"(*Model).prefillSelected", "(*decodeWorkspace).projectGroupedGateUpRange"}
        )

    def test_one_model_preflight_timeout(self):
        root = report.HERE / "one-preflight"
        data = json.loads((root / "result.json").read_bytes())
        raw = gzip.decompress((root / "settle.jsonl.gz").read_bytes())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), data["preflight_sha256"])
        rows = list(map(json.loads, raw.splitlines()))
        self.assertEqual(len(rows), data["samples"])
        self.assertEqual(len(rows), 360)
        self.assertEqual(rows[-1]["elapsed_ns"], data["nanos"])
        self.assertGreater(data["nanos"], 1_800_000_000_000)
        self.assertEqual(max(v["load_one"] for v in rows), data["max_load"])
        self.assertEqual(sorted({v["power"] for v in rows}), data["power"])
        self.assertEqual(min(v["memory"]["free_percent"] for v in rows), data["min_free_percent"])
        self.assertEqual(rows[-1]["memory"]["swapouts"] - rows[0]["memory"]["swapouts"], data["swapouts"])
        self.assertEqual(min(v["free_mib"] for v in rows), data["min_free_mib"])
        self.assertEqual(max(v["free_mib"] for v in rows), data["max_free_mib"])
        self.assertLess(data["max_free_mib"], 4096)
        self.assertEqual(data["loads"], 0)

    def test_compact_protocols(self):
        self.assertNotEqual(shared.plan(), private.plan("N"))
        self.assertNotEqual(private.plan(), private.plan("N"))
        change = {"S": "N", "Z": "Z"}
        self.assertEqual(paired_trace.STEPS, 70)
        self.assertEqual(Counter(paired_trace.ORDER[1:]), dict(ZN=2, NZ=2))
        self.assertEqual(list(one.cells("trace")), list(one.cells("clocks")))
        for batch, cell in one.cells("trace"):
            trace = list(one.schedule("trace", batch, cell))
            self.assertEqual(trace, list(one.schedule("clocks", batch, cell)))
            self.assertEqual("".join(a for _, a in trace), "ZNNZZNNZZN")
        n = 0
        self.assertEqual(list(one.cells("ZN")), list(one.cells("NZ")))
        for batch, cell in one.cells("ZN"):
            a = list(one.schedule("ZN", batch, cell))
            b = list(one.schedule("NZ", batch, cell))
            self.assertEqual(a, [(i, change[k]) for i, k in direct.schedule(batch, cell, "S")])
            self.assertEqual(b, [a[i ^ 1] for i in range(len(a))])
            n += len(a)
        self.assertEqual(n, 114)
        with self.assertRaises(ValueError):
            one.executable("Z")

    def test_exported_stage_attribution(self):
        root = report.HERE
        data = json.loads((root / "stagecheck.json").read_bytes())
        self.assertEqual(
            data["runtime"], json.loads((root / "verified-compact.json").read_bytes())["N"]["runtime"]
        )
        self.assertTrue(report.sha(data["overlay"]))
        self.assertNotEqual(data["overlay"], data["runtime"])
        for i, case in enumerate(data["cases"]):
            rows, ref, projection, joined, attention, head, digest = case
            self.assertEqual((int(rows), ref), (1 + i // 2, str(bool(i % 2)).lower()))
            self.assertEqual(int(projection) + 3 * int(joined), 196)
            self.assertEqual(int(joined) + int(attention), 28)
            self.assertEqual(int(joined), 28 if i == 0 else 0)
            self.assertEqual(int(head), 1)
            self.assertTrue(report.sha(digest))
            self.assertEqual(digest, data["cases"][i ^ 1][-1])
        self.assertEqual(len(data["cases"]), 4)
        patch = (root / "probe.patch.txt").read_text()
        names = [line[6:] for line in patch.splitlines() if line.startswith("+++ b/")]
        self.assertEqual(
            names,
            [
                "scripts/context_sweep_current.py",
                "scripts/context_sweep_timing.py",
                "scripts/context_sweep_timing_test.py",
                "testdata/probes/context_sweep_stage_replay_test.go",
                "testdata/probes/context_sweep_timing.go",
            ],
        )

    def test_control_copy(self):
        fixture = json.loads((report.HERE / "switch.json").read_bytes())
        self.assertEqual(fixture["order"], "ZNNZ")
        self.assertEqual(fixture["steps_per_replay"], 7)
        self.assertEqual([r[0] for r in fixture["cells"]], ["2", "1"])
        for _, workspace, kv, logits in fixture["cells"]:
            self.assertGreater(int(workspace), 0)
            self.assertTrue(report.sha(kv) and report.sha(logits))
        with self.assertRaises(ValueError):
            shared.reference("func (x *Model) unrelated() {}")

    def test_compact_replays(self):
        root = report.HERE / "one"
        data = one.score(root)
        self.assertEqual(data, json.loads((root / "result.json").read_bytes()))
        self.assertEqual(data["passed"], all(run["passed"] for run in data["runs"].values()))
        self.assertEqual(list(data["runs"]), ["ZN", "NZ"])
        shared_build = shared.manifest(root / "ZN", "shared")
        for mode in ("NZ", "trace"):
            self.assertEqual(shared_build, shared.manifest(root / mode, "shared"))
        clocked = shared.manifest(root / "clocks", "clocks")
        self.assertNotEqual(shared_build["binary_sha256"], clocked["binary_sha256"])
        self.assertEqual(
            shared_build["fixture_files"]["fixed_reference_test.go"],
            clocked["fixture_files"]["fixed_reference_test.go"],
        )
        self.assertEqual(shared_build["diagnostic"]["runtime"], clocked["diagnostic"]["runtime"])
        stats = impact.score()
        self.assertEqual(stats, json.loads((root / "impact.json").read_bytes()))
        for order, run in data["runs"].items():
            env = run["environment"]
            self.assertEqual(env["binary"], shared_build["binary_sha256"])
            self.assertEqual(env["all_replays"], 114)
            self.assertEqual(run["candidate"], "N")
            self.assertFalse(run["screened"])
            self.assertEqual(run["passed"], all(run["checks"].values()))
            self.assertEqual(len(run["checks"]), 11)
            for name, cell in run["cells"].items():
                count = 24 if name == "dual" else 8
                self.assertEqual(set(cell["arms"]), {"Z", "N"})
                v = stats[order][name]
                self.assertEqual(v["whole"]["pairs"], count)
                self.assertEqual(v["whole"]["all"]["median"], cell["ratios"]["total"]["ratio"])
                self.assertEqual(
                    sum(r["saved_ns"] - r["lost_ns"] for r in v["by_position"]),
                    v["whole"]["saved_ns"] - v["whole"]["lost_ns"],
                )
                self.assertEqual(len(v["by_position"]), 7)
                self.assertEqual(v["following_six"]["pairs"], count)
            dual = run["cells"]["dual"]
            self.assertEqual((dual["workspace_bytes"], dual["kv_bytes"]), (1288304, 242221056))
            with self.assertRaises(ValueError):
                one.ordinary(root / order, order[::-1])

    def test_compact_traces(self):
        folder = report.HERE / "one" / "trace"
        result = one.diagnostics(folder, "trace")
        self.assertEqual(result, json.loads((folder / "result.json").read_bytes()))
        clock = folder.parent / "clocks"
        jobs = one.diagnostics(clock, "clocks")
        self.assertEqual(jobs, json.loads((clock / "result.json").read_bytes()))
        for receipt in (result, jobs):
            self.assertEqual(receipt["environment"]["all_replays"], 20)
            self.assertEqual(set(receipt["cells"]), {"dual", "target"})
        split_by_arm = occupancy.score()
        self.assertEqual(split_by_arm, json.loads((folder.parent / "occupancy.json").read_bytes()))
        for cell, measured in result["cells"].items():
            for arm, values in measured.items():
                s = values["scheduler"]
                self.assertEqual(s["steps"], 28)
                expected = 113 if cell == "target" else (225 if arm == "Z" else 141)
                self.assertEqual(s["dispatches_per_step"], expected)
                self.assertLessEqual(s["worker"]["events"], 4 * 28 * expected)
                layer = values["layer"]
                self.assertLessEqual(sum(layer["counts"].values()), s["worker"]["events"])
                comp = split_by_arm["compact"][cell][arm]
                self.check_time_totals(comp, values["quarters"])
                total = comp["all"]["means_ns"]
                m = layer["mean_ns"]
                self.assertAlmostEqual(total["wake_alone"] + total["wake_with_running"], m["wake_and_wait"])
                self.assertEqual(total["owner_ready"], m["owner_ready"])
                self.assertEqual(total["four"], m["four"])
                self.assertGreaterEqual(m["wake_union"], m["wake_and_wait"])
                self.assertLessEqual(m["no_worker_wake"], m["wake_and_wait"])
                self.assertAlmostEqual(sum(values["workers"]["share"]), 1.0)
                self.assertEqual(sum(values["workers"]["delay_ns"]) / 28, s["worker"]["mean_sum_ns_per_step"])
                path = jobs["cells"][cell][arm]
                self.check_phase_totals(split_by_arm["jobs"][cell][arm], path["quarters"])
                self.assertEqual(path["steps"], 28)
                for sample in (values, path):
                    split = sample["quarters"]
                    self.assertEqual(split["count"], 7)
                    self.assertLessEqual(split["fast"]["means_ns"]["wall"], split["slow"]["means_ns"]["wall"])
                durations = path["mean_per_step"]
                self.assertEqual(durations["groups"], expected)
                self.assertAlmostEqual(durations["span"], sum(durations[k] for k in archive.PATH))
        with self.assertRaises(ValueError):
            paired_trace.load_steps(folder, "a" * 64)

    def test_compact_cli(self):
        folder = report.HERE / "cli-n"
        result = command.score(folder)
        self.assertEqual(result, json.loads((folder / "result.json").read_bytes()))
        self.assertEqual(result["signature"], command.score(report.HERE / "cli-s")["signature"])
        self.assertEqual(result["build"]["arm"], "N")
        self.assertEqual(
            result["build"]["runtime"],
            json.loads((report.HERE / "verified-compact.json").read_bytes())["N"]["runtime"],
        )

    def test_impact_uses_the_direct_median(self):
        # Halfway between 1/3 and 1/2 rounds differently if divided first.
        pairs = [(10, 1), (3, 1), (2, 1), (1, 1)]
        result = impact.describe(pairs)
        self.assertEqual(result["all"]["median"], 5 / 12)
        self.assertEqual(result["wins"], 3)
        self.assertEqual(result["leave_one_out"]["median"], [1 / 3, 1 / 2])

    def test_compact_streams(self):
        folder = report.HERE / "long"
        result = long_stream.score(folder)
        self.assertEqual(result, json.loads((folder / "result.json").read_bytes()))
        total = result["total"]
        self.assertEqual((total["pulses"], total["streams"]), (46, 76))
        self.assertEqual(total["paired_ticks"] + total["ticks"], 76 * 64)
        for cell, measured in result["cells"].items():
            count = 12 if cell == "dual" else 8
            self.assertEqual(len(measured["controls"]), 2 if cell == "dual" else 0)
            for arm, values in measured["arms"].items():
                self.assertEqual(values["pulses"], count)
                self.assertEqual(values["ticks"] + values["paired_ticks"], values["streams"] * 64)
                self.assertEqual(values["streams"], count * (2 if cell == "dual" else 1))
                self.assertGreaterEqual(values["median_release_ns"], values["last_event"]["median_ns"])
                self.assertLessEqual(result["high_water"][arm]["kv"], 1024 << 20)
            for k in ("release", "first", "eighth", "final", "after_eight", "gap", "maximum", "cpu"):
                comparison = measured["comparisons"][k]
                self.assertEqual(len(comparison["passes"]), 2)
                self.assertEqual(len(comparison["orders"]), 2)
                self.assertGreater(comparison["ratio"], 0)
                self.assertLessEqual(comparison["wins"], count)

    def test_compact_stream_guards(self):
        with gzip.open(report.HERE / "long" / "journal.jsonl.gz", "rt") as f:
            p = next(x for x in map(json.loads, f) if x["event"] == "pulse")
        sample = p["result"]
        long_stream.verify(p, sample, {})
        for change in (dict(ticks=63), dict(released=1), dict(prefix=2045), dict(kv=(1024 << 20) + 1)):
            with self.assertRaises(ValueError):
                long_stream.verify(p, {**sample, **change}, {})
        x, y = sample["streams"]
        for change in (
            dict(IDs="a" * 64),
            dict(Text="b" * 64),
            dict(Full="c" * 64),
            dict(Received=x["Received"][:-1]),
            dict(Received=[1] * 64),
        ):
            with self.assertRaises(ValueError):
                long_stream.verify(p, {**sample, "streams": [{**x, **change}, y]}, {})

    def test_sse_events(self):
        def event(name, data):
            return b"event: " + name + b"\ndata: " + json.dumps(data).encode() + b"\n\n"

        token = event(b"token", dict(token_id=4, text="piece"))
        value = dict(
            token_ids=[4], text="piece", prompt_tokens=1024, completion_tokens=1, finish_reason="length"
        )
        end = event(b"done", value)
        seq = iter([10, 20, 30])
        s = service.read_sse(io.BytesIO(b": keep-alive\n\n" + token + end), 1, lambda: next(seq))
        self.assertEqual((s["times"], s["end"]), ([10], 30))
        self.assertNotIn("text", s)
        for bad in (
            token,
            end,
            token + end + end,
            token + end + b"\n",
            token + event(b"done", dict(value, text="modified")),
            token + event(b"done", dict(value, token_ids=[7])),
            token + end.replace(b"event: done", b"event: error"),
            token + end[:-1],
            b": keep-alive\n" + end,
        ):
            with self.assertRaises(ValueError):
                service.read_sse(io.BytesIO(bad), 1)

    def test_sse_accounting(self):
        ref = json.loads((report.HERE / "cli-s/result.json").read_bytes())
        sig = {k: v for k, v in ref["signature"].items() if k in ("completion", "finish", "text", "ids")}
        times = list(range(10, 650, 10))
        answer = dict(first=ref["first"], signature=sig, times=times, end=646)
        stats = dict(
            submitted=1,
            completed=1,
            released=1,
            input_tokens=1,
            generated_tokens=64,
            ticks=64,
            prefix_hits=1,
            prefix_tokens_reused=1023,
        )
        r = dict(delta=stats, kv=224 << 20, prefix=112 << 20, workspace=8907264, streams=[answer])
        meta = dict(kind="mixed", order="A")
        service.verify(r, meta, {})
        for key in stats:
            with self.subTest(key=key), self.assertRaises(ValueError):
                service.verify(dict(r, delta=dict(stats, **{key: stats[key] + 1})), meta, {})
        for altered in (
            dict(answer, first="a" * 64),
            dict(answer, signature=dict(sig, text="b" * 64)),
            dict(answer, times=[10] * 64),
            dict(answer, end=639),
        ):
            with self.assertRaises(ValueError):
                service.verify(dict(r, streams=[altered]), meta, {})
        # Both clients must reach the end before scoring the remaining segment.
        second = dict(times=[16 * i for i in range(1, 65)], end=1040)
        pulse = dict(result=dict(streams=[answer, second]))
        m = service.measures(pulse)
        self.assertEqual([m[k] for k in ("first", "eighth", "remaining", "finish")], [16, 128, 896, 1040])
        second["times"].pop()
        self.assertNotIn("remaining", service.measures(pulse))

    def test_service_orders(self):
        plan = list(service.schedule())
        self.assertEqual(len(plan), 46)
        self.assertEqual(Counter(x["kind"] for x in plan), dict(warm=2, mixed=40, control=4))
        for cell, expected in (("single", 8), ("dual", 12)):
            mixed = [r for r in plan if r["cell"] == cell and r["kind"] == "mixed"]
            self.assertEqual(len(mixed), 2 * expected)
            self.assertEqual(Counter(r["arm"] for r in mixed[::2]), dict(Z=expected // 2, S=expected // 2))
            if cell == "dual":
                self.assertEqual(
                    Counter((r["arm"], r["order"]) for r in mixed[::2]),
                    {(a, b): 3 for a in "ZS" for b in ("AB", "BA")},
                )
            for a, b in zip(mixed[::2], mixed[1::2]):
                self.assertEqual(a["order"], b["order"])
                self.assertNotEqual(a["arm"], b["arm"])

    def test_sustained_http(self):
        d = report.HERE / "sustained"
        actual = service.score(d)
        self.assertEqual(actual, json.loads((d / "result.json").read_bytes()))
        self.assertEqual(actual["streams"], 76)
        self.assertEqual(set(actual["peak_rss_bytes"]), {"Z", "S"})
        self.assertTrue(all(v > 0 for v in actual["peak_rss_bytes"].values()))
        # The 64-row prefill chunk leaves 4*d + 2*kd + 2*hidden
        # floats per row. Both clients retain logits. Scores round
        # to a KV page once for each of the four worker lanes.
        retained = 64 * (4 * 3072 + 2 * 1024 + 2 * 8192) + 2 * 128256
        strides = [((1023 + n + 31) // 32) * 32 for n in (8, 64)]
        short, full = [4 * (retained + 4 * stride) for stride in strides]
        self.assertEqual(full - short, 512)
        kv = 1024 * 2 * 28 * 1024 * 2
        for arm in "ZS":
            self.assertEqual(
                actual["high_water"][arm],
                dict(workspace=full, kv=2 * kv, prefix=kv),
            )
        for k, r in actual["cells"].items():
            n = 8 if k == "single" else 12
            for arm, u in r["arms"].items():
                self.assertEqual(u["pulses"], n)
                self.assertEqual(u["ticks"] + u["paired"], u["tokens"])
            self.assertEqual(len(r["controls"]), 0 if k == "single" else 2)
            self.assertIn("eighth", r["comparisons"])
            self.assertIn("finish", r["comparisons"])

    def test_client_order_and_influence(self):
        x = clients.influence([(100, 50), (100, 100), (100, 300)])
        self.assertEqual(x["all"]["median"], 1)
        self.assertEqual(x["leave_one_out"]["median"], [0.75, 2])
        self.assertEqual(x["leave_one_out"]["total"], [0.75, 2])
        self.assertEqual(clients.influence([(1, 1), (10, 5), (1, 3)])["all"]["total"], 0.75)
        with self.assertRaises(ValueError):
            clients.influence([(100, 50), (100, 100)])
        actual = clients.score()
        self.assertEqual(actual, json.loads((report.HERE / "sustained/clients.json").read_bytes()))
        self.assertEqual(actual["finish"]["dual"]["pairs"], 12)
        self.assertEqual(actual["finish"]["single"]["pairs"], 8)

    def test_intervals(self):
        # The QKV-only path also has a gap between Gate and Up.
        def span(n):
            return [n if k == "span" else 0 for k in archive.COLUMNS]

        arm = dict(
            path=[dict(gate=span(5), up=span(10), down=span(20))],
            gaps=[dict(gate=0, up=1, down=2)],
            sample=dict(ns=[40]),
        )
        m = report.transition([arm])
        self.assertEqual(m["gate_up"]["median_ns"], 16)
        self.assertEqual(m["gate_to_down"]["median_ns"], 38)
        self.assertEqual(m["before_down"]["median_ns"], 2)
        self.assertEqual(m["outside"]["median_ns"], 2)

    def test_direct_layout(self):
        guarded = json.loads((report.HERE / "platform.json").read_bytes())
        initial = json.loads((report.HERE / "verified.json").read_bytes())
        for a in "PC":
            self.assertEqual(guarded[a]["runtime"], initial[a]["runtime"])
            self.assertNotEqual(guarded[a]["probe"], initial[a]["probe"])
        self.assertEqual(
            guarded["P"]["probe"],
            json.loads((report.HERE / "verified-ladder.json").read_bytes())["P"]["probe"],
        )
        layout = json.loads((report.HERE / "direct/layout.json").read_bytes())
        builds = direct.manifest(report.HERE / "direct", "P")
        self.assertEqual(layout["binaries"], {a: m["binary_sha256"] for a, m in builds.items()})
        self.assertEqual(len(layout["symbols"]), 12)
        helper = layout["symbols"]["(*Model).prefillSelected"]
        self.assertEqual([helper[a]["symbol_bytes"] for a in "ZP"], [10752, 11392])
        for name in (
            "(*kernelExecutor).run",
            "(*kernelExecutor).parallel",
            "(*decodeWorkspace).projectGroupedGateUpRange",
            "(*decodeWorkspace).projectAndAttendRow",
            "(*decodeWorkspace).projectAndAttendRowRange",
        ):
            rec = layout["symbols"][name]
            self.assertEqual(rec["Z"]["mnemonic_sha256"], rec["P"]["mnemonic_sha256"])
            self.assertFalse(rec["same_words"])

    def test_command(self):
        result = command.score(report.HERE / "cli")
        self.assertEqual(result, json.loads((report.HERE / "cli/result.json").read_bytes()))
        z = json.loads((report.HERE.parent / "static/cli/result.json").read_bytes())
        self.assertEqual(result["signature"], z["signature"])
        self.assertEqual(result["build"]["arm"], stream.policy(2))
        self.assertEqual(len(result["first"]), 64)

    def test_receipts(self):
        actual = report.score()
        expected = json.loads((report.HERE / "result.json").read_bytes())
        self.assertEqual(actual, expected)
        self.assertEqual(sum(r["environment"]["replays"] for r in actual.values()), 336)
        for record in actual.values():
            env = record["environment"]
            self.assertEqual(env["initial_swapouts"], env["final_swapouts"])
            self.assertGreaterEqual(env["minimum_free"], 30)
        t = actual["T"]
        self.assertEqual(t["environment"]["binary"], actual["R"]["environment"]["binary"])
        self.assertNotEqual(t["environment"]["binary"], actual["G"]["environment"]["binary"])
        self.assertEqual(
            Counter(c["arm"] for c in t["cells"]["dual"]["controls"]), dict.fromkeys(stage.ARMS, 2)
        )
        for a in "WPC":
            self.assertFalse(report.candidate(t["cells"], a + "Z", [1, 0])["passed"])
            cells = copy.deepcopy(t["cells"])
            cells["target"]["comparisons"][a + "Z"]["total"]["ratio"] = 1.021
            self.assertFalse(report.candidate(cells, a + "Z", [0, 0])["checks"]["target"])
            cells["dual"]["comparisons"][a + "Z"]["total"]["strata"]["after"] = 1.002
            self.assertFalse(report.candidate(cells, a + "Z", [0, 0])["checks"]["direction"])


if __name__ == "__main__":
    unittest.main()
