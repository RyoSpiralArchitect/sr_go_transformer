#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the counterbalanced ordinary-build comparison without weights or a Mac."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median

from study import HERE, SPEC, golden, labels, probe, routes
from replay import summarize_rounds

BUILD_SHA = "0b23b9934a2b1205f1fcf4aa80765a3008963f0ed6ca42a48b603353da01a4ee"
PROTOCOL_SHA = "4d780d2a73490faa0b2b1bd7e9432dbae5d2354ddd7577528ab6dfbb8dfb1b90"


def assess(model, path):
    if probe.sha(HERE / "builds.json") != BUILD_SHA or probe.sha(HERE / "protocol.json") != PROTOCOL_SHA:
        raise ValueError("frozen runtime or study design differs")
    start, expected_ready, warms = golden(model)
    memory, rss, profiles = [], [], {}
    events = iter(map(json.loads, path.read_bytes().splitlines()))

    def take(kind, **fields):
        row = next(events, {})
        if row.get("event") != kind or any(row.get(k) != v for k, v in fields.items()):
            raise ValueError(f"expected {kind} {fields}")
        if kind in ("start", "ready", "warm", "round_end", "complete"):
            m = row["memory"]
            if (
                type(m["free_percent"]) is not int
                or not 0 <= m["free_percent"] <= 100
                or type(m["swapouts"]) is not int
                or m["swapouts"] < 0
                or memory
                and m["swapouts"] < memory[-1]["swapouts"]
            ):
                raise ValueError("invalid host memory")
            memory.append(m)
        return row

    take(
        "start",
        model=model,
        cpu=SPEC["cpu"],
        revision=start["revision"],
        files=start["files"],
        protocol=PROTOCOL_SHA,
        builds=BUILD_SHA,
    )
    rounds = defaultdict(list)
    allocs = defaultdict(list)
    for wave, design in enumerate(SPEC["waves"]):
        for arm in design["load"]:
            info = take("ready", wave=wave, arm=arm)["result"]
            if info != dict(expected_ready, routing=routes(model, arm)):
                raise ValueError("actual Q4 routes, Q8 head, model or prompts differ")
        for n in design["sessions"]:
            for arm in design["load"]:
                if take("warm", wave=wave, sessions=n, arm=arm)["result"] != warms[n]:
                    raise ValueError("warm checkpoint or decode differs from the previous release")
            for rnd, order in enumerate(design["orders"]):
                fields = dict(wave=wave, sessions=n, round=rnd)
                times = defaultdict(int)
                for label in labels(order, n):
                    for repeat in range(SPEC["replays_per_sample"]):
                        sample = take("decode", label=label, repeat=repeat, **fields)["result"]
                        if sample["Signature"] != warms[n]["decode"]:
                            raise ValueError("decode signature differs")
                        ns = sample["Ns"]
                        if (
                            len(ns) != SPEC["steps"]
                            or any(type(v) is not int or v <= 0 for v in ns)
                            or any(
                                type(sample[k]) is not int or sample[k] < 0
                                for k in ("Allocations", "Allocated")
                            )
                        ):
                            raise ValueError("invalid timed decode")
                        times[label] += sum(ns)
                        for k in ("Allocations", "Allocated"):
                            allocs[n, label.upper(), k].append(sample[k])
                take("round_end", **fields)
                rounds[n].append((wave, times))
        if model == "llama32-3b":
            for arm in design["load"]:
                last = design["sessions"][-1]
                digest = take("profile", sessions=last, arm=arm)["sha256"]
                if not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise ValueError("invalid profile digest")
                profiles[f"{arm}-{last}"] = digest
        sizes = {arm: take("stopped", wave=wave, arm=arm)["rss_kib"] for arm in design["load"]}
        if any(type(v) is not int or v <= 0 for v in sizes.values()):
            raise ValueError("invalid resident RSS")
        rss.append(sizes)
    take("complete")
    end = object()
    if next(events, end) is not end:
        raise ValueError("trailing events")
    free = min(m["free_percent"] for m in memory)
    swap = memory[-1]["swapouts"] - memory[0]["swapouts"]
    memory_ok = free >= SPEC["limits"]["min_free_percent"] and swap <= SPEC["limits"]["max_new_swapouts"]
    cases = {}
    for n, samples in sorted(rounds.items()):
        case = summarize_rounds(samples, n, SPEC)
        jitter = max(a["median_abs_from_one"] for a in case["repeat"].values())
        case["passed"] = case["passed"] and memory_ok and 1 - case["median_paired_time_ratio"] > jitter
        for k, title in (
            ("Allocations", "median_allocations_per_replay"),
            ("Allocated", "median_allocated_bytes_per_replay"),
        ):
            case[title] = {a: median(allocs[n, a, k]) for a in "AB"}
        cases[str(n)] = case
    return dict(
        revision=start["revision"],
        journal_sha256=probe.sha(path),
        routing=routes(model, "B"),
        sessions=cases,
        min_free_percent=free,
        new_swapouts=swap,
        rss_after_cases_kib=rss,
        profile_sha256=profiles,
        passed=all(c["passed"] for c in cases.values()),
    )


def all_models(directory):
    results = {m: assess(m, directory / (m + ".jsonl")) for m in SPEC["models"]}
    return dict(
        models=results,
        qualified_by_sessions={
            str(n): all(r["sessions"][str(n)]["passed"] for r in results.values()) for n in (1, 2)
        },
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--directory", type=Path, default=HERE)
    args = cli.parse_args()
    print(json.dumps(all_models(args.directory), indent=2, allow_nan=False))
