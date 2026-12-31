# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Serve the two admission variants with coalescing on, using the existing SSE client."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys

import admission_check as policy
import stagger
from stagger import require
from paired import clients
from verify_actor import PAGE


def schedule(order):
    for arm in order:
        yield arm, "warm", -1, "A"
    yield from policy.stage.schedule(order, 8)


def run(model, inputs, folder, bins, wave):
    require(wave in (0, 1), "unknown wave")
    order = ("DP", "PD")[wave]
    manifest = json.loads((inputs / "manifest.json").read_text())
    prompts = {}
    for letter in "ABCHJ":
        key = letter + "64"
        text = (inputs / (key + ".txt")).read_text()
        require(sha256(text.encode()).hexdigest() == manifest[key]["sha"], "input changed")
        prompts[letter] = text
    folder.mkdir(exist_ok=False)
    ports = {}
    previous = stagger.http.FLAGS
    flags = list(previous)
    flags[flags.index("-kv-mib") + 1] = "21"
    try:
        stagger.http.FLAGS = [*flags, "-coalesce-prefill"]
        with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as pool:
            for arm in order:
                require(sha256((bins / arm).read_bytes()).hexdigest() == policy.SERVERS[arm],
                        "unexpected binary")
                ports[arm] = stack.enter_context(stagger.serve(bins / arm, model, folder, arm, 16, False))
            for arm, *args in schedule(order):
                stagger.collect(pool, ports[arm], prompts, arm, *args, 64, 16, wave)
    finally:
        stagger.http.FLAGS = previous
    stagger.emit(complete=True, wave=wave, order=order, length=64, coalescing=["D", "P"])


def verify(rows, wave, seen):
    require(wave in (0, 1), "wave")
    order = ("DP", "PD")[wave]
    plan = list(schedule(order))
    require(len(rows) == len(plan) + 5, "incomplete wave")
    require(rows[-1] == dict(complete=True, wave=wave, order=order, length=64, coalescing=["D", "P"]),
            "unexpected server configuration")
    for arm, start, end in zip(order, rows[:2], reversed(rows[-3:-1]), strict=True):
        require(start["arm"] == arm == end["arm"] and start["binary"] == policy.SERVERS[arm]
                and start["prefix"] is False and start["chunk"] == 16 and start["load_ns"] > 0
                and end["code"] == 0 and end["peak_rss_bytes"] > 0, "server startup or exit")
    high = defaultdict(lambda: (0, 0, 0))
    pairs, issues = defaultdict(dict), []
    for expected, row in zip(plan, rows[2:-3], strict=True):
        arm, group, i, cohort = expected
        require(expected == (row["arm"], row["group"], row["pair"], row["cohort"])
                and row["wave"] == wave, "changed order")
        values, on_time = clients.observe(row, 64, seen)
        if not on_time:
            issues.append(f"{wave}/{arm}/{cohort}/{i}/issue-lag")
        steps, shared, pages, peak, scratch, _ = policy.expected(arm, cohort)
        c, count = row["delta"], len(cohort)
        require(c["ticks"] == len(steps) and c["coalesced"] == shared and c["gc_cycles"] >= 0
                and c["input_tokens"] == count * 64 - shared and c["prefix_tokens_reused"] ==
                c["prefix_hits"] == 0 and c["generated_tokens"] == 8 * count and
                c["released"] == c["completed"] == c["submitted"] == count, "accounting")
        high[arm] = tuple(map(max, high[arm], (pages * PAGE, peak, scratch)))
        require((row["kv"], row["peak"], row["workspace"]) == high[arm], "storage")
        if group != "warm":
            pairs[wave, group, i, cohort][arm] = values
    return pairs, issues


if __name__ == "__main__":
    model, inputs, folder, bins, wave = sys.argv[1:]
    run(Path(model), Path(inputs), Path(folder), Path(bins), int(wave))
