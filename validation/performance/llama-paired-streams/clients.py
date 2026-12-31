# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay ordinary paired SSE clients for the split terminal policy."""

from collections import defaultdict

import stage_paired
from stagger import LAG_NS, require, schedule
from verify_actor import PAGE, timing
from verify_http import ZERO


def observe(row, n, seen):
    cohort, streams = row["cohort"], row["streams"]
    clients = len(cohort)
    require(row["idle"] == dict.fromkeys(ZERO, 0) and row["workers"] == 4, "active at end")
    require(row["length"] == n and row["chunk"] == (16 if n == 64 else 64), "configuration")
    require(len(streams) == clients and streams[0]["start"] == 0, "client count")
    if clients == 2:
        require(row["mid"] == dict(active=1, computing=1, submitted=1, ticks=0),
                "leader must be computing its first tick")
    else:
        require(row["mid"] == {}, "single should not see a peer")
    for letter, stream in zip(cohort, streams):
        times = stream["times"]
        require(len(times) == 8 and all(type(t) is int for t in times) and
                0 <= stream["start"] < times[0] and times[-1] <= stream["end"], "event sequence")
        require(stream["first"] == stream["ids"] and
                (stream["ids"], stream["text"], stream["finish"], 8) == seen[letter, n, 8],
                "unexpected text or tokens")
    # The actor clock also measures absolute event times and within-stream gaps.
    # Only the follower's first event needs its own send origin here.
    start = streams[-1]["start"]
    values = timing([streams[0]["times"], streams[-1]["times"]])
    values["follow"] = (streams[-1]["times"][0] - start) / 1e6
    return values, clients == 1 or LAG_NS <= start < LAG_NS + 20_000_000


def expected(n, cohort, share):
    if len(cohort) == 1:
        return (11, 3, 16, 2480640) if n == 64 else (23, 33, 64, 8907264)
    if share:
        return (12, 6, 16, 2993664) if n == 64 else (39, 66, 64, 8907264)
    return (19, 5, 32, 4959744) if n == 64 else (46, 64, 64, 8907264)


def wave(rows, n, index, binaries, seen):
    arms = ("DP", "PD")[index]
    require(rows[-1] == dict(complete=True, wave=index, order=arms, length=n,
                             enabled=True), "incomplete wave")
    for arm, start, end in zip(arms, rows[:2], reversed(rows[-3:-1]), strict=True):
        require(start["arm"] == arm == end["arm"] and start["binary"] == binaries[arm] and
                start["prefix"] is False and start["chunk"] == (16 if n == 64 else 64) and
                start["load_ns"] > 0 and end["code"] == 0 and end["peak_rss_bytes"] > 0,
                "binary, configuration or exit")
    plan, observations = list(schedule(arms, index, n)), rows[2:-3]
    require(len(plan) == len(observations), "wrong number of observations")
    pairs, issues = defaultdict(dict), []
    high = defaultdict(lambda: (0, 0, 0))
    for (arm, group, i, cohort), row in zip(plan, observations):
        require((arm, group, i, cohort, index) == (row["arm"], row["group"], row["pair"],
                                                 row["cohort"], row["wave"]), "changed order")
        values, on_time = observe(row, n, seen)
        if not on_time:
            issues.append(f"{index}/{arm}/{cohort}/{i}/issue-lag")
        copied = n - 1 if arm == "P" and group == "matching" else 0
        ticks, pages, peak, scratch = expected(n, cohort, copied)
        c, count = row["delta"], len(cohort)
        require(c["ticks"] == ticks and c["coalesced"] == copied and c["gc_cycles"] >= 0
                and c["input_tokens"] == count * n - copied and c["prefix_tokens_reused"] ==
                c["prefix_hits"] == 0 and c["generated_tokens"] == 8 * count and
                c["released"] == c["completed"] == c["submitted"] == count, "accounting")
        high[arm] = tuple(map(max, high[arm], (pages * PAGE, peak, scratch)))
        require((row["kv"], row["peak"], row["workspace"]) == high[arm],
                "storage high-water mark")
        if group != "warm":
            pairs[index, group, i, cohort][arm] = values
    return pairs, issues
