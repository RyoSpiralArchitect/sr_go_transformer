# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the staggered actor trial and the separate untimed numerical probes."""

from collections import defaultdict

from stage import scenarios
from verify_http import require, summarize

PAGE = 3670016


def check_run(record, mode, manifest, seen, fingerprints):
    events = record["rows"]
    setup, plan = events[0], scenarios(mode)
    require(setup["version"] == "go1.27.1" and setup["prompt"] == manifest["A1024"]["ids"]
            and setup["load"] > 0 and len(events) == 1 + len(plan), "actor inventory")
    pairs = defaultdict(dict)
    for row, case in zip(events[1:], plan):
        require(row["Case"] == case, "actor order")
        n, arm, order = case["Length"], case["Arm"], case["Order"]
        copied = arm == "P" and "C" not in order
        together = case["Delay"] == 0
        check_ticks(row, n, copied, together)
        for i, letter in enumerate(order):
            key = (letter, n, 8)
            answer = row["IDs"][i], row["Text"][i], row["Reason"][i], len(row["Times"][i])
            require(row["Prompt"][i] == manifest[letter + str(n)]["ids"]
                    and answer[2:] == ("length", 8) and seen.setdefault(key, answer) == answer,
                    "changed actor completion")
            if mode != "actor":
                probe = row["Probe"][i]
                hashes = probe["Logits"] + [probe["KV"]]
                require(len(hashes) == 9 and all(len(h) == 64 and
                        all(x in "0123456789abcdef" for x in h) for h in hashes)
                        and probe["End"] == n + 7 and fingerprints.setdefault(key, probe) == probe,
                        "logits, KV or position changed")
        if mode == "actor" and case["Group"] != "warm":
            k = 0, case["Group"], case["Round"], order
            pairs[k][arm] = timing(row["Times"])
    return summarize(pairs)


def check_ticks(row, n, copied, together):
    if n == 64:
        steps = [[16, 16 if together else 0]] + [[16, 16]] * 3 + [[1, 1]] * 7
        if not (copied or together):
            steps.extend([[9, 0]] + [[1, 0]] * 7)
        pages = 6 if copied or together else 5
    else:
        steps = [[64, 0]] + [[32, 32]] * 30 + [[1, 1]] * 7
        if not copied:
            steps.extend([[57, 0]] + [[1, 0]] * 7)
        pages = 66 if copied else 64
    reused = (48 if n == 64 else 992) if copied else 0
    stats = row["Stats"]
    idle = ("active", "queue", "kv_reserved_bytes", "rejected", "canceled", "failed",
            "slow_consumers", "computing", "admission_used", "prefix_hits", "prefix_bytes",
            "prefix_tokens_reused")
    require(row["Chunks"] == steps and stats["ticks"] == len(steps) and
            stats["peak_tick_tokens"] == (32 if n == 64 else 64), "unexpected tick shape")
    require(all(stats[k] == 0 for k in idle) and stats["kernel_workers"] == 4 and
            stats["completed"] == stats["submitted"] == stats["released"] == 2 and
            stats["generated_tokens"] == 16 and stats["input_tokens"] == 2*n - reused and
            stats.get("coalesced_tokens", 0) == reused, "actor counters")
    require(stats["kv_allocated_bytes"] == pages * PAGE and
            stats["workspace_float_bytes"] == (4959744 if n == 64 else 8907264),
            "actor storage")


def timing(streams):
    lead, follow = streams
    for series in streams:
        require(series[0] > 0 and all(y > x for x, y in zip(series, series[1:])), "clock")
    g, h = [max(y-x for x, y in zip(s, s[1:])) for s in streams]
    values = dict(lead=lead[0], follow=follow[0], lead_last=lead[-1], last=max(lead[-1], follow[-1]),
                  lead_gap=g, gap=max(g, h), lead_span=lead[-1]-lead[0], skew=abs(lead[0]-follow[0]))
    return {key: value/1e6 for key, value in values.items()}


def misses(summary):
    problems = []
    for group in ("pair", "different"):
        limits = dict(lead=1.05, lead_gap=1.10, gap=1.10, follow=1.05, last=1.05)
        if group == "pair":
            limits.update(follow=.97, last=.97)
            for key in ("follow", "last"):
                if summary[group][key]["wins"] < 6:
                    problems.append(group + "/" + key + "-wins")
        for key, limit in limits.items():
            if summary[group][key]["ratio"] > limit:
                problems.append(group + "/" + key)
    return problems
