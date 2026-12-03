# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the two diagnostic streams and the ordinary balanced measurement."""
from fractions import Fraction
import json
import re
from statistics import median

from bench import PHASES, SPEC, ORDERS, arms_for, header, manifest, probe, require, schedule

HASH = re.compile("[0-9a-f]{64}")


def whole(n, minimum=0):
    return type(n) is int and n >= minimum


def route_matches(reply, arm, sessions, prefix):
    shared = arm == "B" and prefix >= 1024
    layers = SPEC["steps"] * 24
    expected = (layers, layers if shared else 0, 0 if shared else sessions * 14 * layers,
                sessions * 2 * layers if shared else 0, sessions * 2 * layers if shared else 0)
    names = ("attention_calls", "shared_calls", "per_head_calls", "three_calls", "four_calls")
    return tuple(reply[k] for k in names) == expected


def signature(reply, sessions, prefix):
    sig = reply["signature"]
    require(len(sig["logits"]) == len(sig["ids"]) == SPEC["steps"] + 1 and
            all(HASH.fullmatch(h) for h in sig["logits"]) and HASH.fullmatch(sig["kv_sha256"]) and
            all(len(step) == sessions and all(whole(i) and i < 151936 for i in step) for step in sig["ids"]) and
            sig["positions"] == [prefix + SPEC["steps"]] * sessions and whole(sig["kv_bytes"], 1),
            "invalid decode signature")
    require(len(reply["ns"]) == SPEC["steps"] and all(whole(n, 1) for n in reply["ns"]) and
            all(whole(reply[k]) for k in ("bytes", "allocations", "workspace_bytes")), "invalid decode measurement")
    return sig


def summarize(samples, prefix):
    mixed, same = [], []
    ordinary = {arm: [] for arm in "AB"}
    for order, pair in zip(ORDERS, samples, strict=True):
        first, second = pair
        t0, t1 = sum(first["ns"]), sum(second["ns"])
        if order[0] == order[1]:
            same.append(abs(Fraction(t1, t0) - 1))
        else:
            for arm, sample in zip(order, pair):
                ordinary[arm].append(sample)
            mixed.append(Fraction(t1, t0) if order == "AB" else Fraction(t0, t1))
    ratio = median(mixed)
    noise = median(same)
    wins = sum(r < 1 for r in mixed)
    limit = {128: Fraction(103, 100), 1024: Fraction(102, 100), 4096: Fraction(98, 100)}[prefix]
    passed = ratio <= limit and (prefix != 4096 or (wins >= 3 and 1 - ratio > noise))
    counters = {}
    for arm, group in ordinary.items():
        counters[arm] = {key: median(r[key] for r in group) for key in ("bytes", "allocations", "workspace_bytes")}
        counters[arm]["seven_forwards_ns"] = median(sum(r["ns"]) for r in group)
    return dict(median_ratio=float(ratio), wins=wins, mixed_ratios=list(map(float, mixed)),
                same_arm_median_absolute_change=float(noise), passed=passed, ordinary_medians=counters)


class Stream:
    def __init__(self, path, previous_end=-1):
        self.rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        self.i = 0
        self.last = previous_end
        self.free = []
        self.swaps = []

    def take(self, event, **fields):
        require(self.i < len(self.rows), "incomplete journal")
        row = self.rows[self.i]
        self.i += 1
        require(row["event"] == event and all(row[k] == v for k, v in fields.items()), "unexpected event or schedule")
        require(whole(row["time_ns"]) and row["time_ns"] >= self.last, "event clock went backwards")
        if self.i == 1:
            require(row["time_ns"] > self.last, "phase must start after the previous phase ended")
        self.last = row["time_ns"]
        mem = row["memory"]
        require(whole(mem["swapouts"]) and whole(mem["free_percent"]) and mem["free_percent"] <= 100, "invalid memory counters")
        self.free.append(mem["free_percent"])
        self.swaps.append(mem["swapouts"])
        return row


def score(archive, builds):
    builds_ab = manifest(builds, "AB")
    for mode in ("ordinary", "stage"):
        require(builds_ab["A"]["binaries"][mode] != builds_ab["B"]["binaries"][mode], "identical arm binaries")
    refs, prep_refs, summaries, timings, stages, prefills = {}, {}, {}, {}, {}, {}
    journal_hashes, free, swaps = {}, [], []
    parity, routes = True, True
    previous_end = -1
    for phase in PHASES:
        arms = arms_for(phase)
        path = archive / (phase + ".jsonl")
        stream = Stream(path, previous_end)
        journal_hashes[phase] = probe.sha(path)
        stream.take("start", **header(phase, builds))
        pids, accumulated = set(), {}
        for arm in arms:
            r = stream.take("ready", arm=arm)["reply"]
            require(r["ready"] is True and r["workers"] == 4 and r["shape"] == [24, 896, 14, 2, 64] and
                    r["format"] == "f16" and r["instrumented"] is (phase != "ordinary") and
                    whole(r["pid"], 1) and r["pid"] not in pids, "incorrect resident identity")
            pids.add(r["pid"])
        for event, arm, fields in schedule(phase):
            row = stream.take(event, arm=arm, **fields)
            r = row["reply"]
            sessions, prefix = fields["sessions"], fields["prefix"]
            key = f"{sessions}/{prefix}"
            if event == "prepare":
                require(r["prefix"] == prefix and r["sessions"] == sessions and
                        r["positions"] == [prefix] * sessions and
                        all(HASH.fullmatch(r[k]) for k in ("prompt_sha256", "first_logits_sha256", "kv_sha256")) and
                        whole(r["prefill_ns"], 1), "invalid prepared prefix")
                accumulated[arm, sessions] = accumulated.get((arm, sessions), 0) + r["prefill_ns"]
                require(r["cumulative_prefill_ns"] == accumulated[arm, sessions], "incorrect prefill total")
                p = {k: r[k] for k in ("prompt_sha256", "first_logits_sha256", "kv_sha256", "positions")}
                parity &= prep_refs.setdefault(key, p) == p
                prefills.setdefault(key, {}).setdefault(phase, {})[arm] = {
                    k: r[k] for k in ("prefill_ns", "cumulative_prefill_ns")}
                continue
            sig = signature(r, sessions, prefix)
            parity &= refs.setdefault(key, sig) == sig and sig["logits"][0] == prep_refs[key]["first_logits_sha256"]
            if event == "attention":
                require(whole(r["attention_ns"], 1) and r["attention_ns"] <= sum(r["ns"]), "invalid stage duration")
                routes &= route_matches(r, arm, sessions, prefix)
                stages.setdefault(key, {})[arm] = {
                    k: r[k] for k in ("attention_ns", "attention_calls", "shared_calls", "per_head_calls", "three_calls", "four_calls")}
                stages[key][arm]["forward_ns"] = sum(r["ns"])
            elif event == "timed":
                pairs = timings.setdefault(key, [[] for _ in ORDERS])
                pairs[fields["pair"] - 1].append(r)
        for arm in arms:
            row = stream.take("exit", arm=arm, code=0)
            require(row["reply"] == {"stopped": True}, "resident did not exit cleanly")
        stream.take("complete")
        previous_end = stream.last
        require(stream.i == len(stream.rows), "events after completion")
        free.extend(stream.free)
        swaps.extend(stream.swaps)
    for key, samples in timings.items():
        summaries[key] = dict(**summarize(samples, int(key.split("/")[1])),
                              diagnostics=stages[key], prefill=prefills[key])
    pressure = min(free) >= 30 and min(swaps) == max(swaps)
    passed = parity and routes and pressure and all(s["passed"] for s in summaries.values())
    return dict(passed=passed, selected="B" if passed else "A", exact=parity, routes=routes,
                memory_passed=pressure, min_free_percent=min(free), new_swapouts=max(swaps)-min(swaps),
                journal_sha256=journal_hashes, cells=summaries)
