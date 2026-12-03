#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the paired first-wave order diagnostic without model weights."""
import argparse
from collections import defaultdict
import hashlib
import json
from math import sqrt
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-single-20261202"
SWAP = str.maketrans("AaBb", "BbAa")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def same(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def number(value, minimum=0):
    return type(value) is int and value >= minimum


def arm_for(label):
    return {"A": "A", "B": "C"}[label.upper()]


def round_summary(slots):
    totals = {a: sum(sum(s["repeats_ns"]) for s in slots if s["arm"] == a) for a in ("A", "C")}
    return {"slots": slots, "total_ns": totals, "c_over_a": totals["C"] / totals["A"]}


def hotspot(rounds, pos):
    rnd, index = pos["round"], pos["slot"]
    slots = rounds[rnd]["slots"]
    picked = slots[index]
    other, = [s for s in slots if s["arm"] == picked["arm"] and s["slot"] != index]
    a, b = picked["repeats_ns"], other["repeats_ns"]
    return dict(round=rnd, slot=index, arm=picked["arm"], other_slot=other["slot"],
                repeats_ns=a, other_repeats_ns=b, ratio=sum(a) / sum(b))


def verdict(blocks, cutoff):
    pairs = []
    for oi, ri in ((0, 1), (3, 2)):
        original, reversed_block = blocks[oi], blocks[ri]
        f, r = original["median_c_over_a"], reversed_block["median_c_over_a"]
        hs = [a["ratio"] > cutoff and b["ratio"] > cutoff
              for a, b in zip(original["hotspots"], reversed_block["hotspots"])]
        pairs.append(dict(original_block=oi, reversed_block=ri, original_c_over_a=f, reversed_c_over_a=r,
                          balanced_arm_factor=sqrt(f*r), orientation_factor=sqrt(f/r),
                          direction_flip=f > 1 and r < 1, hotspot_excess_in_both=hs))
    if all(p["original_c_over_a"] <= 1 for p in pairs):
        outcome = "initial_delay_not_reproduced"
    elif all(p["direction_flip"] and all(p["hotspot_excess_in_both"]) for p in pairs):
        outcome = "delay_followed_measurement_slots"
    else:
        outcome = "inconclusive"
    return outcome, pairs


def score(path):
    protocol = (HERE / "protocol.json").read_bytes()
    spec = json.loads(protocol)
    builds = (PRIOR / "builds.json").read_bytes()
    history = (PRIOR / "ordinary" / "llama-first.jsonl").read_bytes()
    require(digest(builds) == spec["parent_builds_sha256"] and digest(history) == spec["parent_journal_sha256"],
            "changed parent manifest or journal")
    manifests = json.loads(builds)
    legacy = list(map(json.loads, history.splitlines()))
    prior_start = legacy[0]
    ready = next(x["result"] for x in legacy if x["event"] == "ready")
    warm = next(x["result"] for x in legacy if x["event"] == "warm")
    require(spec["blocks"] == ["original", "reversed", "reversed", "original"] and
            spec["orders"] == ["AabB", "aBAb", "BbaA", "bABa"], "unexpected first-wave design")
    raw = path.read_bytes()
    events = iter(map(json.loads, raw.splitlines()))
    time_ns, swapouts = 0, None
    free = []

    def take(event, **fields):
        nonlocal time_ns, swapouts
        row = next(events, None)
        require(isinstance(row, dict) and row.get("event") == event and
                all(k in row and same(row[k], v) for k, v in fields.items()), f"expected {event} {fields}")
        require(number(row["time_ns"], time_ns+1), "non-increasing event time")
        time_ns = row["time_ns"]
        if event in ("start", "block_start", "ready", "warm", "round_end", "block_end", "complete"):
            mem = row["memory"]
            pct, swaps = mem["free_percent"], mem["swapouts"]
            require(number(pct, spec["min_free_percent"]) and pct <= 100 and number(swaps), "invalid memory sample")
            if swapouts is None:
                swapouts = swaps
            require(swaps == swapouts, "swapout count changed")
            free.append(pct)
        return row

    take("start", protocol=digest(protocol), collector=digest((HERE / "collect.py").read_bytes()),
         builds=digest(builds), parent_journal=digest(history), model=spec["model"], files=prior_start["files"],
         revision=prior_start["revision"], cpu=spec["cpu"], binaries={a: manifests[a]["binary"] for a in ("A", "C")})
    blocks, pids, timings = [], set(), set()
    for block, order in enumerate(spec["blocks"]):
        take("block_start", block=block, order=order)
        live = {}
        for arm in spec["load_and_prepare_order"]:
            row = take("ready", block=block, arm=arm, result=ready)
            pid = row["pid"]
            require(number(pid, 1) and pid not in pids, "reused or invalid resident process")
            live[arm] = pid
            pids.add(pid)
        for arm in spec["load_and_prepare_order"]:
            take("warm", block=block, arm=arm, pid=live[arm], result=warm)
        rounds = []
        counters = defaultdict(list)
        for rnd, base in enumerate(spec["orders"]):
            labels = base if order == "original" else base.translate(SWAP)
            slots = []
            for index, label in enumerate(labels):
                arm = arm_for(label)
                samples = []
                for repeat in range(spec["replays_per_slot"]):
                    last = time_ns
                    row = take("decode", block=block, round=rnd, slot=index, label=label, arm=arm,
                               pid=live[arm], repeat=repeat)
                    result = row["result"]
                    ns = result["Ns"]
                    require(isinstance(ns, list) and len(ns) == spec["steps"] and all(number(n, 1) for n in ns),
                            "invalid forward timing vector")
                    begin, end = row["begin_ns"], row["end_ns"]
                    require(number(begin, last) and number(end, begin+1) and end <= time_ns and sum(ns) <= end-begin,
                            "impossible decode interval")
                    require(tuple(ns) not in timings, "duplicated timing vector")
                    timings.add(tuple(ns))
                    require(same(result["Signature"], warm["decode"]), "changed decoder signature")
                    for key in ("Allocations", "Allocated"):
                        require(number(result[key]), "invalid allocation counter")
                        counters[arm, key].append(result[key])
                    samples.append(sum(ns))
                slots.append(dict(slot=index, label=label, arm=arm, repeats_ns=samples))
            rounds.append(round_summary(slots))
            take("round_end", block=block, round=rnd)
        for arm in spec["load_and_prepare_order"]:
            row = take("stopped", block=block, arm=arm, pid=live[arm], code=0)
            require(number(row["rss_kib"], 1), "invalid stopped process RSS")
        take("block_end", block=block, order=order)
        blocks.append(dict(block=block, order=order, rounds=rounds, pids=live,
                           median_c_over_a=median(r["c_over_a"] for r in rounds),
                           hotspots=[hotspot(rounds, p) for p in spec["hotspots"]],
                           allocation_medians={arm: {k: median(counters[arm,k]) for k in ("Allocations", "Allocated")}
                                               for arm in ("A","C")}))
    take("complete")
    sentinel = object()
    require(next(events, sentinel) is sentinel, "trailing events")
    outcome, pairs = verdict(blocks, spec["min_hotspot_ratio_exclusive"])
    return dict(verdict=outcome, source_sha256=digest(raw), blocks=blocks, pairs=pairs,
                exact_replays=len(timings), processes=len(pids), min_free_percent=min(free), new_swapouts=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    print(json.dumps(score(parser.parse_args().journal), indent=2, allow_nan=False))
