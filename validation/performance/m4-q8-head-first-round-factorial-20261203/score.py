#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify and score the first-round M4 warmup and measurement order experiment."""
import argparse
from collections import defaultdict
from fractions import Fraction
import hashlib
import json
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent / "m4-q8-head-order-20261203"
BUILDS = HERE.parent / "m4-q8-head-single-20261202" / "builds.json"


def require(test, message):
    if not test:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def same(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def factor_effects(cells, threshold):
    cutoff = Fraction(str(threshold))
    ratios = {(c["panel"], c["warm"], c["timed"]): Fraction(c["total_ns"]["C"], c["total_ns"]["A"])
              for c in cells}
    effects = {}
    exact = {}
    for axis in ("warm", "timed"):
        contrasts = []
        for panel in range(2):
            for fixed in ("AC", "CA"):
                if axis == "warm":
                    late, early = ratios[panel, "AC", fixed], ratios[panel, "CA", fixed]
                else:
                    late, early = ratios[panel, fixed, "AC"], ratios[panel, fixed, "CA"]
                contrast = late / early
                exact[axis, panel, fixed] = contrast
                contrasts.append(dict(panel=panel, fixed_order=fixed, late_c_over_a=float(late),
                                      early_c_over_a=float(early), ratio=float(contrast)))
        stratified = [exact[axis, panel, fixed] for panel in range(2) for fixed in ("AC", "CA")]
        classification = "unresolved"
        if all(r > cutoff for r in stratified):
            classification = "consistently_late_slower"
        elif all(r < 1 / cutoff for r in stratified):
            classification = "consistently_early_slower"
        effects[axis] = dict(classification=classification, contrasts=contrasts)
    interaction = [dict(panel=p, ratio=float(exact["timed", p, "AC"] / exact["timed", p, "CA"]))
                   for p in range(2)]
    return effects, interaction


def score(path):
    protocol = (HERE / "protocol.json").read_bytes()
    spec = json.loads(protocol)
    manifests = BUILDS.read_bytes()
    history = (PARENT / "events.jsonl").read_bytes()
    require(sha(manifests) == spec["parent_builds_sha256"] and sha(history) == spec["parent_journal_sha256"]
            and sha((PARENT / "collect.py").read_bytes()) == spec["parent_collector_sha256"], "parent inputs changed")
    legacy = list(map(json.loads, history.splitlines()))
    start = legacy[0]
    ready = {row["arm"]: row["result"] for row in legacy if row.get("block") == 0 and row["event"] == "ready"}
    warm = {row["arm"]: row["result"] for row in legacy if row.get("block") == 0 and row["event"] == "warm"}
    builds = json.loads(manifests)
    require(spec["load_order"] == "AC" and spec["orders"] == {"AC": "AabB", "CA": "BbaA"}
            and spec["replays_per_slot"] == 2 and spec["steps"] == 7, "invalid first-round geometry")
    panels = spec["panels"]
    require(len(panels) == 2 and len(panels[0]) == 4 and panels[1] == panels[0][::-1] and
            {(c["warm"], c["timed"]) for c in panels[0]} == {(w, t) for w in ("AC", "CA") for t in ("AC", "CA")},
            "expected reversed complete panels")
    raw = path.read_bytes()
    events = iter(map(json.loads, raw.splitlines()))
    last_time, memory_samples = 0, []

    def take(event, **fields):
        nonlocal last_time
        r = next(events, None)
        require(isinstance(r, dict) and r.get("event") == event
                and all(k in r and same(r[k], v) for k, v in fields.items()), f"expected {event} {fields}")
        require(integer(r["time_ns"], last_time + 1), "non-increasing event time")
        last_time = r["time_ns"]
        if event != "decode":
            mem = r["memory"]
            require(integer(mem["free_percent"], spec["min_free_percent"]) and mem["free_percent"] <= 100
                    and integer(mem["swapouts"]), "invalid memory sample")
            require(not memory_samples or mem["swapouts"] == memory_samples[0]["swapouts"], "swapouts changed")
            memory_samples.append(mem)
        return r

    def interval(r, after):
        begin, end = r["begin_ns"], r["end_ns"]
        require(integer(begin, after) and integer(end, begin + 1) and end <= r["time_ns"],
                "impossible worker interval")
        return end - begin

    take("start", protocol=sha(protocol), collector=sha((HERE / "collect.py").read_bytes()),
         parent_journal=sha(history), parent_collector=spec["parent_collector_sha256"], builds=sha(manifests),
         binaries={a: builds[a]["binary"] for a in "AC"}, model=spec["model"], cpu=spec["cpu"],
         files=start["files"], revision=start["revision"])
    processes, timings, cells = set(), set(), []
    for panel, conditions in enumerate(panels):
        for cell, orders in enumerate(conditions):
            where = dict(panel=panel, cell=cell)
            sequence = dict(warm_order=orders["warm"], timed_order=orders["timed"])
            take("cell_start", **where, **sequence)
            live = {}
            for arm in spec["load_order"]:
                pid = take("ready", **where, arm=arm, result=ready[arm])["pid"]
                require(integer(pid, 1) and pid not in processes, "invalid or reused resident PID")
                live[arm] = pid
                processes.add(pid)
            for arm in orders["warm"]:
                after = last_time
                interval(take("warm", **where, arm=arm, pid=live[arm], result=warm[arm]), after)
            slots, counts, totals = [], defaultdict(list), dict(A=0, C=0)
            for slot, label in enumerate(spec["orders"][orders["timed"]]):
                arm = {"A": "A", "B": "C"}[label.upper()]
                samples = []
                for repeat in range(spec["replays_per_slot"]):
                    after = last_time
                    r = take("decode", **where, round=0, slot=slot, label=label, arm=arm, pid=live[arm], repeat=repeat)
                    result = r["result"]
                    ns = result["Ns"]
                    require(isinstance(ns, list) and len(ns) == spec["steps"] and all(integer(n, 1) for n in ns)
                            and sum(ns) <= interval(r, after), "invalid decoder timing")
                    require(tuple(ns) not in timings, "reused timing vector")
                    timings.add(tuple(ns))
                    require(same(result["Signature"], warm[arm]["decode"]), "decoder signature changed")
                    for key in ("Allocations", "Allocated"):
                        require(integer(result[key]), "invalid allocation counter")
                        counts[arm, key].append(result[key])
                    samples.append(sum(ns))
                slots.append(dict(slot=slot, label=label, arm=arm, repeats_ns=samples))
                totals[arm] += sum(samples)
            for arm in spec["load_order"]:
                r = take("stopped", **where, arm=arm, pid=live[arm], code=0)
                require(integer(r["rss_kib"], 1), "invalid worker RSS")
            take("cell_end", **where, **sequence)
            tokens = 2 * spec["replays_per_slot"] * spec["steps"]
            alloc = {a: {k: median(counts[a, k]) for k in ("Allocations", "Allocated")} for a in "AC"}
            cells.append(dict(**where, **orders, pids=live, slots=slots, total_ns=totals,
                              tok_s={a: tokens * 1e9 / totals[a] for a in "AC"},
                              c_over_a=totals["C"] / totals["A"], allocation_medians=alloc))
    take("complete")
    sentinel = object()
    require(next(events, sentinel) is sentinel, "unexpected trailing events")
    effects, interaction = factor_effects(cells, spec["factor_threshold"])
    return dict(source_sha256=sha(raw), exact_replays=len(timings), processes=len(processes),
                min_free_percent=min(m["free_percent"] for m in memory_samples), new_swapouts=0,
                cells=cells, effects=effects, interaction=interaction)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("journal", type=Path)
    print(json.dumps(score(cli.parse_args().journal), indent=2, allow_nan=False))
