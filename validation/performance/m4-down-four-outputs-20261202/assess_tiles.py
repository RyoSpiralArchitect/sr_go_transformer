#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Validate the captured operands, live tile calls and every paired M4 duration."""

import argparse
import json
from pathlib import Path
from statistics import median

from measure_tiles import HERE, SPEC, header, previous, probe, same, schedule, validate_output


def require(ok, message):
    if not ok:
        raise ValueError(message)


def positive_int(x, lower=1):
    return type(x) is int and x >= lower


def summary(ratios):
    return dict(pairs=len(ratios), median=median(ratios), faster=sum(r < 1 for r in ratios),
                minimum=min(ratios), maximum=max(ratios))


def assess(path):
    old = previous()
    stream = iter(map(json.loads, path.read_bytes().splitlines()))

    def take(**fields):
        row = next(stream, None)
        require(isinstance(row, dict) and all(k in row and same(row[k], v) for k, v in fields.items()),
                "missing or out-of-order event")
        return row

    start = take(phase="start", header=header())
    swap = start["memory"]["swapouts"]
    free = []
    limits = SPEC["limits"]

    def memory(m):
        require(positive_int(m["swapouts"], 0) and m["swapouts"] == swap and
                positive_int(m["free_percent"], limits["min_free_percent"]) and m["free_percent"] <= 100,
                "invalid memory observation")
        free.append(m["free_percent"])

    memory(start["memory"])
    pids, timings = set(), set()
    process, ratios, counters = [], [], []
    by_first, control, durations = {2: [], 4: []}, {2: [], 4: []}, {2: [], 4: []}
    end = 0
    for run, design in enumerate(SPEC["runs"]):
        pid, sequence, run_ratios = None, 0, []
        for phase, op in schedule(design):
            row = take(phase=phase, op=op, run=run)
            if phase == "ready":
                pid = row["pid"]
                require(positive_int(pid) and pid not in pids, "expected a fresh process")
                pids.add(pid)
            require(same(row["pid"], pid), "process changed within crossover")
            memory(row["before"])
            memory(row["after"])
            require(positive_int(row["begin"], end + 1) and positive_int(row["end"], row["begin"] + 1),
                    "invalid request interval")
            end = row["end"]
            validate_output(row, old)
            if phase not in ("prime", "pair"):
                continue
            result = row["result"]
            sequence += 1
            require(same(result["sequence"], sequence), "duplicate or missing native sweep")
            ns = result["ns"]
            require(isinstance(ns, list) and len(ns) == 2 and all(positive_int(x) for x in ns) and
                    sum(ns) <= end - row["begin"], "invalid native durations")
            key = tuple(sorted(ns))
            require(key not in timings, "duplicate native durations")
            timings.add(key)
            count = [result[k] for k in ("allocations", "bytes", "gc")]
            require(all(positive_int(x, 0) for x in count), "invalid allocation or GC counter")
            if phase == "prime":
                continue
            counters.append(count)
            first, second = result["tiles"]
            if first == second:
                control[first].append(ns[1] / ns[0])
            else:
                by_tile = dict(zip(result["tiles"], ns))
                r = by_tile[4] / by_tile[2]
                ratios.append(r)
                by_first[first].append(r)
                run_ratios.append(r)
                for tile in durations:
                    durations[tile].append(by_tile[tile])
        take(phase="exit", run=run, pid=pid, code=0)
        process.append(summary(run_ratios))
    missing = object()
    require(next(stream, missing) is missing, "trailing events")
    overall = summary(ratios)
    noise = median(abs(r - 1) for values in control.values() for r in values)
    checks = dict(median=overall["median"] <= limits["max_median_ratio"],
                  wins=overall["faster"] >= limits["min_faster_pairs"],
                  both_processes=all(p["median"] < 1 for p in process),
                  both_orders=all(median(v) < 1 for v in by_first.values()),
                  exceeds_same_kernel_variation=1 - overall["median"] > noise)
    return dict(journal_sha256=probe.sha(path), target=overall, by_process=process,
                by_first_tile={str(k): summary(v) for k, v in by_first.items()},
                same_tile_second_over_first={str(k): summary(v) for k, v in control.items()},
                same_tile_median_absolute_change=noise,
                median_ms_per_sweep={str(k): median(v) / 1e6 for k, v in durations.items()},
                evaluated_projections=2 * len(counters) * SPEC["layers"] * SPEC["steps"],
                max_pair_allocations=max(c[0] for c in counters), max_pair_bytes=max(c[1] for c in counters),
                pair_gc_cycles=sum(c[2] for c in counters), min_free_percent=min(free), new_swapouts=0,
                checks=checks, passed=all(checks.values()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("journal", nargs="?", default=HERE / "events.jsonl", type=Path)
    print(json.dumps(assess(cli.parse_args().journal), indent=2, allow_nan=False))
