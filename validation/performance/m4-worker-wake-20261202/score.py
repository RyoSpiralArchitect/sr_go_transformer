#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reconstruct every round and check the frozen adoption decision."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from statistics import median

from trial import HERE, SPEC, golden, probe, same_json
from replay import summarize_rounds

PROTOCOL_SHA = "8e1baca61bf74cd453760016550c6b5cf68bcc7b4008ba2ceed5b9604ab821e5"
BUILDS_SHA = "b2a180e828c7b56933fecf410030126515d7a5a16db85431ac351d74a44e7bbd"


def score(
    model, path, diagnostic=False, *, archive=HERE, protocol_sha=PROTOCOL_SHA,
    builds_sha=BUILDS_SHA, candidate_executor_bytes=None,
):
    if probe.sha(archive / "protocol.json") != protocol_sha or probe.sha(archive / "builds.json") != builds_sha:
        raise ValueError("study inputs changed")
    baseline, ready, warms = golden(model)
    rows = iter(map(json.loads, path.read_bytes().splitlines()))
    memory, rss, traces = [], [], {}
    rounds, allocations, allocated = defaultdict(list), defaultdict(list), defaultdict(list)

    def take(event, **fields):
        r = next(rows, {})
        if (
            not isinstance(r, dict)
            or r.get("event") != event
            or any(k not in r or not same_json(r[k], v) for k, v in fields.items())
        ):
            raise ValueError(f"expected {event} {fields}")
        if event in ("start", "ready", "warm", "round_end", "complete"):
            m = r["memory"]
            if (
                type(m["free_percent"]) is not int
                or not 0 <= m["free_percent"] <= 100
                or type(m["swapouts"]) is not int
                or m["swapouts"] < 0
                or memory
                and m["swapouts"] < memory[-1]["swapouts"]
            ):
                raise ValueError("invalid memory counters")
            memory.append(m)
        return r

    take(
        "start",
        model=model,
        diagnostic=diagnostic,
        cpu=SPEC["cpu"],
        revision=baseline["revision"],
        files=baseline["files"],
        protocol=protocol_sha,
        builds=builds_sha,
    )
    waves = SPEC["waves"][:1] if diagnostic else SPEC["waves"]
    for wave, design in enumerate(waves):
        for arm in design["load"]:
            expected = ready
            if arm == "B" and candidate_executor_bytes is not None:
                expected = dict(ready, executor_bytes=candidate_executor_bytes)
            if not same_json(take("ready", wave=wave, arm=arm)["result"], expected):
                raise ValueError("model, dispatch, or executor footprint differs")
        for n in design["sessions"]:
            for arm in design["load"]:
                if not same_json(take("warm", wave=wave, sessions=n, arm=arm)["result"], warms[n]):
                    raise ValueError("checkpoint or warm decode differs")
            if diagnostic:
                for arm in design["load"]:
                    trace = take("trace", arm=arm, sessions=n)
                    if not same_json(trace["result"], warms[n]["decode"]) or not re.fullmatch(
                        "[0-9a-f]{64}", trace["sha256"]
                    ):
                        raise ValueError("invalid diagnostic replay")
                    traces[f"{arm}-{n}"] = trace["sha256"]
                continue
            for rnd, order in enumerate(design["orders"]):
                fields = dict(wave=wave, sessions=n, round=rnd)
                times = defaultdict(int)
                for label in order if n == 1 else order[::-1]:
                    for repeat in range(SPEC["replays_per_sample"]):
                        r = take("decode", label=label, repeat=repeat, **fields)["result"]
                        if not same_json(r["Signature"], warms[n]["decode"]):
                            raise ValueError("sample signature differs")
                        if (
                            len(r["Ns"]) != SPEC["steps"]
                            or any(type(t) is not int or t <= 0 for t in r["Ns"])
                            or any(type(r[k]) is not int or r[k] < 0 for k in ("Allocations", "Allocated"))
                        ):
                            raise ValueError("invalid forward timing or allocation")
                        times[label] += sum(r["Ns"])
                        allocations[n, label.upper()].append(r["Allocations"])
                        allocated[n, label.upper()].append(r["Allocated"])
                take("round_end", **fields)
                rounds[n].append((wave, times))
        sizes = {arm: take("stopped", wave=wave, arm=arm)["rss_kib"] for arm in design["load"]}
        if any(type(v) is not int or v <= 0 for v in sizes.values()):
            raise ValueError("invalid RSS")
        rss.append(sizes)
    take("complete")
    end = object()
    if next(rows, end) is not end:
        raise ValueError("trailing events")
    free = min(m["free_percent"] for m in memory)
    swapped = memory[-1]["swapouts"] - memory[0]["swapouts"]
    limits = SPEC["decision"]
    result = dict(
        journal_sha256=probe.sha(path), min_free_percent=free, new_swapouts=swapped, rss_after_cases_kib=rss
    )
    memory_ok = free >= limits["min_free_percent"] and swapped <= limits["max_new_swapouts"]
    if diagnostic:
        return dict(result, traces=traces, passed=memory_ok)
    # Share the preceding study's paired estimator. Its strict rule applies only to the target.
    scoring = dict(
        steps=SPEC["steps"],
        replays_per_sample=SPEC["replays_per_sample"],
        limits=dict(
            max_median_time_ratio=limits["target_max_median_ratio"],
            min_faster_rounds=limits["target_min_wins"],
            max_wave_time_ratio_exclusive=limits["target_max_wave_ratio_exclusive"],
            min_rounds_both_candidate_samples_beat_both_controls=limits["target_min_separated"],
        ),
    )
    cases = {}
    for n, values in sorted(rounds.items()):
        c = summarize_rounds(values, n, scoring)
        c["median_allocations"] = {arm: median(allocations[n, arm]) for arm in "AB"}
        c["median_allocated_bytes"] = {arm: median(allocated[n, arm]) for arm in "AB"}
        checks = {
            "memory": memory_ok,
            "allocation_count": c["median_allocations"]["A"] == c["median_allocations"]["B"],
        }
        if f"{model}/{n}" == limits["target"]:
            checks["target_timing"] = c["passed"]
            checks["above_repeat_deviation"] = 1 - c["median_paired_time_ratio"] > max(
                v["median_abs_from_one"] for v in c["repeat"].values()
            )
        else:
            checks["guard_median"] = c["median_paired_time_ratio"] <= limits["guard_max_median_ratio"]
            checks["guard_waves"] = max(c["wave_ratios"]) <= limits["guard_max_wave_ratio"]
        c.update(checks=checks, passed=all(checks.values()))
        cases[str(n)] = c
    return dict(result, sessions=cases, passed=all(c["passed"] for c in cases.values()))


def all_models(directory=HERE):
    models = {m: score(m, directory / (m + ".jsonl")) for m in SPEC["models"]}
    diagnostic = score("llama32-3b", directory / "diagnostic.jsonl", True)
    return dict(
        models=models,
        diagnostic=diagnostic,
        qualified=all(v["passed"] for v in models.values()) and diagnostic["passed"],
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--directory", type=Path, default=HERE)
    args = cli.parse_args()
    print(json.dumps(all_models(args.directory), indent=2, allow_nan=False))
