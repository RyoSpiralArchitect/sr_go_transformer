#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify every live capture and pair before summarizing paired 16/8 times."""

import argparse
import json
from pathlib import Path
import re
from statistics import median

from experiment import HERE, SPEC, design, header, probe, same_json


def require(valid, message):
    if not valid:
        raise ValueError(message)


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def stats(values):
    return dict(pairs=len(values), median=median(values), faster=sum(x < 1 for x in values),
                minimum=min(values), maximum=max(values))


def assess(path):
    old = design()
    expected = old["witness"]
    events = iter(map(json.loads, path.read_bytes().splitlines()))

    def take(event, **fields):
        row = next(events, None)
        require(isinstance(row, dict) and row.get("event") == event, "missing or out-of-order " + event)
        require(all(k in row and same_json(row[k], v) for k, v in fields.items()), "identity or order at " + event)
        return row

    start = take("start", **header())
    mem = []
    swap = start["memory"]["swapouts"]
    limits = SPEC["limits"]

    def memory(sample):
        require(integer(sample["free_percent"]) and limits["min_free_percent"] <= sample["free_percent"] <= 100,
                "invalid free memory")
        require(integer(sample["swapouts"]) and 0 <= sample["swapouts"] - swap <= limits["max_new_swapouts"],
                "swapouts during collection")
        mem.append(sample["free_percent"])

    memory(start["memory"])
    last_end = 0
    pids = set()
    seen_samples = set()
    seen_width_pairs = set()
    layer_ids = None
    ratios, by_process = [], []
    by_first = {8: [], 16: []}
    controls = {8: [], 16: []}
    times = {8: [], 16: []}
    gc_events, allocated, mallocs = [], [], []
    layers = SPEC["layers"]
    boundaries = layers * SPEC["steps"]
    count = boundaries * (SPEC["outputs"] // 2)

    for index, run in enumerate(SPEC["runs"]):
        def message(event, **fields):
            nonlocal last_end
            row = take(event, process=index, **fields)
            require(integer(row["begin"], last_end + 1) and integer(row["end"], row["begin"] + 1),
                    "invalid request interval")
            last_end = row["end"]
            return row

        memory(take("before_load", process=index)["memory"])
        ready = message("ready")
        pid = ready["pid"]
        require(integer(pid, 1) and pid not in pids, "missing independent native process")
        pids.add(pid)
        require(same_json(ready["result"], old["ready"]), "loaded model differs")
        warm = message("prepare", pid=pid)["result"]
        require(same_json(warm, old["warm"]), "resident checkpoint or logits/KV/IDs differ")
        captured = message("capture", pid=pid)["result"]
        require(same_json(captured["pid"], pid) and same_json(captured["boundaries"], boundaries), "wrong capture")
        for key in ("inputs", "outputs", "signature"):
            require(same_json(captured[key], expected[key]), "live " + key + " differs")
        ids = captured["weights"]
        require(isinstance(ids, list) and len(ids) == layers and
                all(isinstance(layer, dict) and set(layer) == {"Packed", "Scales"} and
                    all(isinstance(h, str) and re.fullmatch(r"[a-f0-9]{64}", h) for h in layer.values())
                    for layer in ids), "invalid weight or scale identities")
        require(len({layer["Packed"] for layer in ids}) == layers, "reused Down weight")
        require(layer_ids is None or ids == layer_ids, "reloaded layer weights or scales differ")
        layer_ids = ids

        for width in run["warm"]:
            live = message("witness", pid=pid)["result"]
            require(same_json(live, dict(pid=pid, width=width, calls=count, outputs=expected["outputs"])),
                    "wrong call count, load width or result")

        within_process = []
        prime = "/".join(map(str, reversed(run["warm"])))
        for sequence, order in enumerate([prime, *run["pairs"]], 1):
            memory(take("before_pair", process=index)["memory"])
            row = message("prime" if sequence == 1 else "pair", pid=pid, order=order)
            widths = [int(w) for w in order.split("/")]
            result = row["result"]
            require(same_json(result["pid"], pid) and same_json(result["sequence"], sequence) and
                    same_json(result["widths"], widths), "wrong process, sequence or width")
            require(same_json(result["outputs"], [expected["outputs"]] * 2), "projection bits differ")
            ns = result["ns"]
            require(isinstance(ns, list) and len(ns) == 2 and all(integer(t, 1) for t in ns)
                    and sum(ns) <= row["end"] - row["begin"], "invalid native timings")
            require(tuple(ns) not in seen_samples, "reused native timings")
            seen_samples.add(tuple(ns))
            require(all(integer(result[k]) for k in ("gc", "bytes", "allocations")), "invalid counters")
            memory(take("after_pair", process=index)["memory"])
            if widths[0] != widths[1]:
                by_width = dict(zip(widths, ns))
                canonical = (by_width[8], by_width[16])
                require(canonical not in seen_width_pairs, "reused width-aligned timings")
                seen_width_pairs.add(canonical)
            if sequence == 1:
                continue
            gc_events.append(result["gc"])
            allocated.append(result["bytes"])
            mallocs.append(result["allocations"])
            if widths[0] == widths[1]:
                controls[widths[0]].append(ns[1] / ns[0])
                continue
            ratio = by_width[16] / by_width[8]
            by_first[widths[0]].append(ratio)
            within_process.append(ratio)
            ratios.append(ratio)
            for width in times:
                times[width].append(by_width[width])
        by_process.append(stats(within_process))

        seal = message("seal", pid=pid)["result"]
        require(same_json(seal, {k: v for k, v in captured.items() if k != "signature"}),
                "captured corpus or quantized weights changed")
        quit_row = message("quit", pid=pid)
        require(same_json(quit_row["result"], {"stopped": True}) and integer(quit_row["rss_kib"], 1),
                "incomplete process exit")
        memory(take("exit", process=index, pid=pid, code=0)["memory"])
    exhausted = object()
    require(next(events, exhausted) is exhausted, "trailing events")
    target = stats(ratios)
    noise = median(abs(r - 1) for values in controls.values() for r in values)
    checks = dict(minimum_improvement=target["median"] <= limits["max_median_ratio"],
                  enough_faster_pairs=target["faster"] >= limits["min_faster_pairs"],
                  both_processes=all(p["median"] < 1 for p in by_process),
                  both_orders=all(median(rows) < 1 for rows in by_first.values()),
                  exceeds_same_width_variation=1 - target["median"] > noise)
    return dict(journal_sha256=probe.sha(path), target=target, by_process=by_process,
                by_first_width={str(w): stats(rows) for w, rows in by_first.items()},
                same_width_second_over_first={str(w): stats(rows) for w, rows in controls.items()},
                same_width_median_absolute_change=noise,
                median_milliseconds_per_sweep={str(w): median(rows) / 1e6 for w, rows in times.items()},
                boundaries_per_sweep=boundaries, calls_per_native_witness=count,
                primary_sweeps=2 * len(ratios), control_sweeps=2 * sum(map(len, controls.values())),
                minimum_free_percent=min(mem), new_swapouts=0, pair_gc_cycles=sum(gc_events),
                max_pair_allocations=max(mallocs), max_pair_allocated_bytes=max(allocated),
                checks=checks, reproduced=all(checks.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", nargs="?", type=Path, default=HERE / "events.jsonl")
    print(json.dumps(assess(parser.parse_args().journal), indent=2, allow_nan=False))
