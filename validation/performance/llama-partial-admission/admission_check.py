# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Offline checks for staggered admission when prefixes end within one chunk."""

from collections import defaultdict

import stage_admission as stage
import paired
from stagger import require
import verify_actor as va
from verify_http import summarize

PROBES = {"D": "45b42a1eeb43df342cfee5239fc98bf761a92f43a2e0b6cc49a54c7f157782ff",
          "P": "080a30dc72d4f810e17cfabb94644efdf2b1307be12e95779a4772f323e9878b",
          "actor": "bab4790e160d5d994e2ddd0dfd41256a760be7586f5c1053b0a51c29231f89db"}
SERVERS = {"D": paired.SERVER, "P": "7cd10ec93cfaf0c6ebcdd78a0f08c08a403ba1fabc6695be5ee430a36b23294c"}
SHARED = {"A64": 64, "B64": 63, "C64": 1, "H64": 8, "J64": 15, "A1024": 1024, "K1024": 63}


def digest(text):
    return isinstance(text, str) and len(text) == 64 and all(t in "0123456789abcdef" for t in text)


def reference(inputs):
    _, old, seen, hashes = paired.reference()
    require(inputs.keys() == SHARED.keys(), "unexpected inputs")
    for k, count in SHARED.items():
        v = inputs[k]
        require(v["shared"] == count and v["length"] == int(k[1:]) and digest(v["ids"]) and
                digest(v["sha"]) and old.get(k, v) == v, "unexpected prompt")
    return seen, hashes


def expected(arm, order, n=64):
    if len(order) == 1:
        return [[16, 0]] * 4 + [[1, 0]] * 7, 0, 3, 16, 2480640, 0
    if "B" in order:
        return [[16, 0], [16, 16], [16, 16], [15, 15]] + [[1, 1]] * 8, 63, 6, 16, 2993664, 0
    common = SHARED[order.replace("A", "") + str(n)] if arm == "P" else 0
    if n == 64:
        steps = [[16, 0]] + [[16, 16]] * 3
        lag, pages, peak, scratch = 16 - common, 5, 32, 4959744
    else:
        steps = [[64, 0]] + [[32, 32]] * 30
        lag, pages, peak, scratch = 64 - common, 64, 64, 8907264
    steps += [[1, 1]] * 7
    if lag == 1:
        # The follower starts decoding on the leader's second event.
        # Both need logits throughout the seven joint decode calls.
        steps += [[1, 0]]
        pages = 6 if n == 64 else 66
        mixed = 0
    else:
        require(lag > 7, "unsupported schedule")
        steps += [[lag - 7, 0]] + [[1, 0]] * 7
        mixed = 7
    return steps, common, pages, peak, scratch, mixed


def check_stats(row, case):
    n, order = case["Length"], case["Order"]
    steps, common, pages, peak, scratch, mixed = expected(case["Arm"], order, n)
    st = row["Stats"]
    idle = ("active", "queue", "kv_reserved_bytes", "rejected", "canceled", "failed",
            "slow_consumers", "computing", "admission_used", "prefix_hits", "prefix_bytes",
            "prefix_tokens_reused")
    require(row["Chunks"] == steps and st["ticks"] == len(steps) and
            st["peak_tick_tokens"] == peak and row["Mixed"] == mixed, "actor schedule")
    require(st["kv_allocated_bytes"] == pages * va.PAGE and st["workspace_float_bytes"] == scratch,
            "actor storage")
    require(st["completed"] == st["released"] == st["submitted"] == len(order)
            and st["input_tokens"] == len(order) * n - common and st["generated_tokens"] == len(order) * 8
            and st["coalesced_tokens"] == common and st["kernel_workers"] == 4
            and all(st[k] == 0 for k in idle), "actor counters")


def check(run, mode, inputs, seen, hashes):
    paired.prefill.guard(run, "m4")
    setup, *rows = run["rows"]
    plan = stage.scenarios(mode)
    require(setup["version"] == "go1.27.1" and setup["prompt"] == inputs["A1024"]["ids"]
            and setup["load"] > 0 and len(rows) == len(plan), "actor inventory")
    pairs = defaultdict(dict)
    for row, case in zip(rows, plan, strict=True):
        require(row["Case"] == case, "actor order")
        n, arm, order = case["Length"], case["Arm"], case["Order"]
        check_stats(row, case)
        for key in ("Prompt", "IDs", "Text", "Reason", "Times"):
            require(len(row[key]) == 2, "record width")
        for i, letter in enumerate(order):
            k = letter, n, 8
            answer = row["IDs"][i], row["Text"][i], row["Reason"][i], len(row["Times"][i])
            require(row["Prompt"][i] == inputs[letter + str(n)]["ids"]
                    and digest(answer[0]) and digest(answer[1]) and answer[2:] == ("length", 8)
                    and all(type(t) is int for t in row["Times"][i]), "actor output")
            if mode == "D":
                seen.setdefault(k, answer)
            require(seen[k] == answer, "changed completion")
            if mode != "actor":
                require(len(row["Probe"]) == 2, "missing probe")
                probe = row["Probe"][i]
                require(len(probe["Logits"]) == 8 and all(map(digest, probe["Logits"]))
                        and digest(probe["KV"]) and probe["End"] == n + 7, "incomplete probe")
                if mode == "D":
                    hashes.setdefault(k, probe)
                require(hashes[k] == probe, "changed logits, KV or position")
        if mode == "actor":
            require("Probe" not in row, "instrumented timing")
        values = va.timing([row["Times"][0], row["Times"][len(order) - 1]])
        if mode == "actor" and case["Group"] != "warm":
            pairs[0, case["Group"], case["Round"], order][arm] = values
    return summarize(pairs)


def misses(scores):
    problems = []
    require(scores.keys() == stage.GROUPS.keys(), "control inventory")
    for group, g in sorted(scores.items()):
        targets = dict(lead=1.05, lead_last=1.05, follow=1.05, last=1.05, gap=1.10, lead_gap=1.10)
        require(all(g[k]["total"] == 16 for k in targets), "pair count")
        if group in ("eight", "fifteen"):
            targets.update(follow=.97, last=1.0)
            if g["follow"]["wins"] < 12:
                problems.append(group + "/follow-wins")
        for key, limit in targets.items():
            if g[key]["ratio"] > limit:
                problems.append(group + "/" + key)
    return problems
