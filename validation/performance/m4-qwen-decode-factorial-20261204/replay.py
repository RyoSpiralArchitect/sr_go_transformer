#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify and score the frozen 4096×2 resident-order timing journal."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
from statistics import median

import collect

require = collect.require
LEGACY = "control-tile"
GROUPED = "post"
CUTOFF = Fraction(105, 100)
# Map each contrast to its numerator and denominator sample identities.
PAIRS = {
    "common": (("C", LEGACY), ("A0", LEGACY)),
    "placebo": (("A1", LEGACY), ("A0", LEGACY)),
    "tile": (("C", GROUPED), ("C", LEGACY)),
}


def integer(value, minimum):
    return type(value) is int and value >= minimum


def same(actual, expected):
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False
    )


def ratio_summary(ratios):
    middle = median(ratios)
    return {
        "count": len(ratios),
        "median_ratio": str(middle),
        "median_over_105": middle > CUTOFF,
        "count_over_105": sum(ratio > CUTOFF for ratio in ratios),
    }


def metrics(reply):
    times = reply["decode_ns"]
    return {
        "decode_7": sum(times),
        "decode_2_4": sum(times[1:4]),
        **{f"decode_step_{step}": ns for step, ns in enumerate(times, start=1)},
        "tile": reply["tile_ns"],
    }


def describe(pairs):
    ratios = {}
    for pair in pairs:
        numerator = metrics(pair["numerator_reply"])
        denominator = metrics(pair["denominator_reply"])
        for metric, ns in numerator.items():
            ratios.setdefault(metric, []).append(Fraction(ns, denominator[metric]))

    def strata(values, fields):
        groups = {}
        for pair, ratio in zip(pairs, values):
            label = "/".join(pair[field] for field in fields)
            groups.setdefault(label, []).append(ratio)
        return {label: ratio_summary(group) for label, group in sorted(groups.items())}

    result = {}
    for metric, values in ratios.items():
        summary = ratio_summary(values)
        summary["ratios"] = [str(value) for value in values]
        summary["by_measurement_order"] = strata(values, ("measurement_order",))
        if pairs[0]["launch_order"] != "same_resident":
            summary["by_launch_order"] = strata(values, ("launch_order",))
            summary["by_launch_and_measurement_order"] = strata(
                values, ("launch_order", "measurement_order")
            )
        result[metric] = summary
    return result


def score(folder):
    manifests = collect.check_builds(folder)
    endpoint, signature, prompt_hash = collect.base.anchor(2, 4096)
    snapshot = collect.snapshot_sha()
    journal = (folder / "trials.jsonl").read_bytes()
    rows = iter(map(json.loads, journal.splitlines()))
    last_clock = -1
    free_percent = []
    swapouts = None
    pids = set()
    replay_counts = {"warm": 0, "timed": 0}

    def take(event, **fields):
        nonlocal last_clock, swapouts
        row = next(rows, None)
        require(isinstance(row, dict) and row.get("event") == event and all(
            key in row and same(row[key], value) for key, value in fields.items()
        ), f"expected {event} {fields}")
        clock = row.get("clock")
        require(integer(clock, last_clock + 1), f"invalid clock at {event} {fields}")
        last_clock = clock
        memory = row["memory"]
        free = memory["free_percent"]
        swaps = memory["swapouts"]
        require(integer(free, 30) and free <= 100 and integer(swaps, 0),
                f"invalid memory sample at {event} {fields}")
        if swapouts is None:
            swapouts = swaps
        require(swaps == swapouts, f"swapouts changed at {event} {fields}")
        free_percent.append(free)
        return row

    def ready(block, label):
        reply = take("ready", block=block, id=label)["reply"]
        pid = reply.get("pid")
        require(integer(pid, 1) and pid not in pids, f"bad or reused PID at {block} {label}")
        require(same(reply, dict(ready=True, instrumented=False, workers=4,
                                 format="f16", shape=[24, 896, 14, 2, 64], pid=pid)),
                f"unexpected resident at {block} {label}")
        pids.add(pid)
        return pid

    def stopped(block, label):
        take("exit", block=block, id=label, reply={"stopped": True}, code=0)

    def sample(event, block, label, mode, **fields):
        reply = take(event, block=block, id=label, mode=mode, **fields)["reply"]
        require(same(reply["signature"], signature) and same(reply["tile_endpoint"], endpoint),
                f"signature or tile endpoint mismatch at {event} {block} {label} {mode}")
        times = reply["decode_ns"]
        require(isinstance(times, list) and len(times) == 7 and all(integer(ns, 1) for ns in times)
                and integer(reply["tile_ns"], 1) and integer(reply["gap_ns"], 0),
                f"invalid timing at {event} {block} {label} {mode}")
        replay_counts[event] += 1
        return reply

    take("start", inputs=collect.inputs(), model=collect.prior.MODEL["files"],
         go=collect.prior.VERSION, cpu="Apple M4", manifests=manifests)
    builder = ready(-1, "builder")
    exported = take("export")["reply"]
    require(same(exported["endpoint"], endpoint) and exported["file_sha256"] == snapshot,
            "builder snapshot differs from the frozen input")
    prepare = exported["prepare"]
    for key, value in dict(sessions=2, prefix=4096, prompt_sha256=prompt_hash,
                           kv_sha256=endpoint["kv_sha256"], positions=endpoint["positions"],
                           first_logits_sha256=endpoint["first_logits_sha256"]).items():
        require(same(prepare[key], value), f"export prepare mismatch for {key}")
    require(integer(prepare["prefill_ns"], 1)
            and integer(prepare["cumulative_prefill_ns"], prepare["prefill_ns"]),
            "invalid export prefill timing")
    stopped(-1, "builder")

    blocks = []
    contrasts = {name: [] for name in PAIRS}
    for index, block in enumerate(collect.blocks()):
        launch = block["launch"]
        live = {label: ready(index, label) for label in launch}
        for label in collect.IDS:
            take("load", block=index, id=label, reply=dict(endpoint=endpoint, file_sha256=snapshot))
        sample("warm", index, "C", GROUPED)
        for label in collect.IDS:
            sample("warm", index, label, LEGACY)

        observed = {name: {} for name in PAIRS}
        for name, label, mode in collect.contrasts(block):
            observed[name][label, mode] = sample("timed", index, label, mode, contrast=name)
        for name, (numerator, denominator) in PAIRS.items():
            replies = observed[name]
            require(len(replies) == 2 and replies.keys() == {numerator, denominator},
                    f"invalid contrast {name} in block {index}")
            numerator_id, denominator_id = numerator[0], denominator[0]
            launch_order = "same_resident"
            if numerator_id != denominator_id:
                launches_first = launch.index(numerator_id) < launch.index(denominator_id)
                launch_order = "numerator_first" if launches_first else "numerator_second"
            measurement_order = "numerator_first" if next(iter(replies)) == numerator else "numerator_second"
            contrasts[name].append(dict(
                numerator_reply=replies[numerator], denominator_reply=replies[denominator],
                launch_order=launch_order, measurement_order=measurement_order,
            ))

        for label in collect.IDS:
            take("verify", block=index, id=label, reply=endpoint)
        for label in reversed(launch):
            stopped(index, label)
        blocks.append(dict(block=index, pids=live, **block))

    take("complete")
    sentinel = object()
    require(next(rows, sentinel) is sentinel, "unexpected trailing events")
    return {
        "exact_replays": sum(replay_counts.values()),
        "exact_timed_replays": replay_counts["timed"],
        "exact_warm_replays": replay_counts["warm"],
        "resident_processes": len(pids),
        "measured_resident_processes": len(pids) - 1,
        "builder_pid": builder,
        "min_free_percent": min(free_percent),
        "swapouts_delta": 0,
        "snapshot_sha256": snapshot,
        "journal_sha256": hashlib.sha256(journal).hexdigest(),
        "slowdown_threshold": str(CUTOFF),
        "blocks": blocks,
        "contrasts": {
            name: dict(numerator=list(numerator), denominator=list(denominator),
                       metrics=describe(contrasts[name]))
            for name, (numerator, denominator) in PAIRS.items()
        },
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    print(json.dumps(score(cli.parse_args().archive), indent=2, allow_nan=False))
