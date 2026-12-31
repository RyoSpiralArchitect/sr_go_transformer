# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check every server record against a paired cold schedule and token baselines."""
from collections import defaultdict
import statistics

from stagger import schedule, require, LAG_NS

NAMES = ("lead", "follow", "lead_last", "last", "lead_gap", "gap", "lead_span", "skew")
ZERO = ("active", "queue_depth", "admission_used", "kv_reserved_bytes", "computing_sessions",
        "rejected_total", "canceled_total", "failed_total", "slow_consumers_total", "prefix_bytes")


def samples(row, n, enabled, seen):
    cohort, streams = row["cohort"], row["streams"]
    group, arm, c = row["group"], row["arm"], row["delta"]
    clients = len(cohort)
    require(row["idle"] == dict.fromkeys(ZERO, 0) and row["workers"] == 4, "active at end")
    require(row["length"] == n and row["chunk"] == (16 if n == 64 else 64), "configuration")
    require(len(streams) == clients and streams[0]["start"] == 0, "client count")
    if clients == 2:
        require(row["mid"] == dict(active=1, computing=1, submitted=1, ticks=0),
                "leader must be computing its first tick")
        require(LAG_NS <= streams[1]["start"] < LAG_NS + 20_000_000, "issue lag")
    else:
        require(row["mid"] == {}, "single should not see a peer")
    expected = (48 if n == 64 else 992) if enabled and arm == "P" and group == "matching" else 0
    ticks = ((11 if n == 64 else 23) if clients == 1 else
             (11 if n == 64 else 38) if expected else (19 if n == 64 else 46))
    require(c["ticks"] == ticks and c["coalesced"] == expected and
            c["gc_cycles"] >= 0, "admission pattern")
    require(c["input_tokens"] == clients*n - expected and c["prefix_tokens_reused"] ==
            c["prefix_hits"] == 0 and c["generated_tokens"] == 8*clients and
            c["released"] == c["completed"] == c["submitted"] == clients, "accounting")
    require(0 < row["workspace"] and 0 < row["peak"] <= 64 and
            0 < row["kv"] <= 7*((n+8+31)//32)*(1 << 20) and
            row["kv"] % 3670016 == 0, "budget")
    first, last, gap = [], [], []
    for letter, stream in zip(cohort, streams):
        times = stream["times"]
        require(len(times) == 8 and all(type(t) is int and t > 0 for t in times) and
                0 <= stream["start"] < times[0] and all(x < y for x, y in zip(times, times[1:]))
                and times[-1] <= stream["end"], "event sequence")
        require(stream["finish"] == "length" and stream["first"] == stream["ids"],
                "incomplete stream")
        key = (letter, n, 8)
        out = (stream["ids"], stream["text"], stream["finish"], 8)
        require(all(len(s) == 64 and all(t in "0123456789abcdef" for t in s) for s in out[:2])
                and seen.setdefault(key, out) == out, "unexpected text or tokens")
        first.append(times[0])
        last.append(times[-1])
        gap.append(max(b-a for a, b in zip(times, times[1:])))
    values = (first[0], first[-1]-streams[-1]["start"], last[0], max(last), gap[0],
              max(gap), last[0]-first[0], max(first)-min(first))
    return {key: v / 1e6 for key, v in zip(NAMES, values)}


def verify_http(rows, n, wave, enabled, binaries, seen, make_plan=schedule):
    arms = ("DP", "PD")[wave]
    opening, middle, closing = rows[:2], rows[2:-3], rows[-3:-1]
    require(rows[-1] == dict(complete=True, wave=wave, order=arms, length=n,
                             enabled=enabled), "incomplete wave")
    for a, row, end in zip(arms, opening, reversed(closing)):
        require(row["arm"] == a == end["arm"] and row["binary"] == binaries[a] and
                row["prefix"] is False and row["chunk"] == (16 if n == 64 else 64) and
                row["load_ns"] > 0 and end["code"] == 0 and end["peak_rss_bytes"] > 0,
                "binary, configuration or exit")
    plan = list(make_plan(arms, wave, n))
    require(len(plan) == len(middle), "wrong number of observations")
    pairs = defaultdict(dict)
    pages, peak = defaultdict(int), defaultdict(int)
    for (arm, k, i, cohort), row in zip(plan, middle):
        require((arm, k, i, cohort, wave) == (row["arm"], row["group"], row["pair"],
                                            row["cohort"], row["wave"]), "changed order")
        values = samples(row, n, enabled, seen)
        # These are high-water marks of the resident engine, including prior requests.
        used = (n+8+31)//32
        if len(cohort) == 2:
            used = 2*used if row["delta"]["coalesced"] else (5 if n == 64 else 64)
        pages[arm] = max(pages[arm], used)
        peak[arm] = max(peak[arm], 16 * len(cohort) if n == 64 else 64)
        scratch = {16: 2480640, 32: 4959744, 64: 8907264}
        require(row["peak"] == peak[arm] and row["kv"] == 3670016 * pages[arm] and
                row["workspace"] == scratch[peak[arm]], "storage high-water mark")
        if k != "warm":
            pairs[wave, k, i, cohort][arm] = values
    return pairs


def summarize(pairs):
    med = statistics.median
    summary = {}
    for group in sorted({k for _, k, _, _ in pairs}):
        rows = [r for key, r in pairs.items() if key[1] == group]
        scores = {}
        for k in NAMES:
            before, after = ([x[a][k] for x in rows] for a in "DP")
            if not all(before):
                continue
            ratios = [b/a for a, b in zip(before, after)]
            scores[k] = dict(before_ms=med(before), after_ms=med(after), ratio=med(ratios),
                             wins=sum(r < 1 for r in ratios), total=len(rows), worst=max(ratios))
        summary[group] = scores
    return summary


def screen(summary, enabled=True):
    misses = []
    for group, scores in sorted(summary.items()):
        targets = dict(lead=1.05, lead_last=1.05, lead_gap=1.10, gap=1.10, follow=1.05, last=1.05)
        if enabled and group == "matching":
            targets.update(follow=.97, last=.97)
            for k in ("follow", "last"):
                if 4 * scores[k]["wins"] < 3 * scores[k]["total"]:
                    misses.append(group + "/" + k + "-wins")
        for key, limit in targets.items():
            if scores[key]["ratio"] > limit:
                misses.append(group + "/" + key)
    return misses
