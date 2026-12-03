#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay a tile journal against its pinned build, schedule and #107 signatures."""
import argparse
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
from statistics import median

import tile
import tile_v2
spec = importlib.util.spec_from_file_location("kv7_replay", tile.PRIOR / "replay.py")
kv7 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kv7)
HASH, Stream, signature, whole = kv7.HASH, kv7.Stream, kv7.signature, kv7.whole

require = tile.require
TILE_KEYS = ("ids", "logits_sha256", "kv_sha256", "kv_bytes", "positions")
PREFIX_KEYS = ("prompt_sha256", "first_logits_sha256", "kv_sha256", "positions")
CALLS = {"layer_projections": 168, "attention": 24, "output_projection": 1}
CANDIDATE = "f9b66fd66b24084b2c0761c57f20add1bb5107dd"
# These manifests pin the production source tree, compiled test-fixture sources
# and resulting executable before either ordinary arm is timed.
BUILD_SHA256 = {
    "A": "7b70559d81579b40133522549ba421da6004e233dac081544ed819429b330bbb",
    "B": "550ec78bb895e52141c3fccb1f32b8e0d7bdc06e0982e5c307936970748c5fde",
}
REPAIRED_SHA256 = {
    "A": "2fed1739df19e09555c7881f0135829df6f7152afec9d83dbadbe3058cf51593",
    "B": "24b290fcfb66fb85497e394501f412c43bb72bad3d45006c9f3466c5bd7e544e",
}
ANCHOR = "ee8022e6b2b881fe51ef9e41fb3f182d2e55d916f5167dd53d5d16c169702df8"


def anchors():
    path = tile.PRIOR / "ordinary.jsonl"
    require(tile.probe.sha(path) == ANCHOR, "#107 comparison artifact changed")
    prepared, decoded = {}, {}
    for row in map(json.loads, path.read_bytes().splitlines()):
        if row.get("arm") != "B" or row.get("prefix") != 4096:
            continue
        sessions = row["sessions"]
        if row["event"] == "prepare":
            prepared[sessions] = row["reply"]
        if row["event"] == "warm":
            decoded[sessions] = signature(row["reply"], sessions, 4096)
    require(set(prepared) == set(decoded) == {1, 2}, "incomplete #107 comparison artifact")
    return prepared, decoded


def identities(builds, phase, candidate, repaired=False):
    arms = "A" if phase == "diagnosis" else "AB"
    require(phase != "pairs" or candidate == CANDIDATE, "unexpected candidate commit")
    identities = {}
    for arm in arms:
        path = builds / (arm + ".json")
        require(tile.probe.sha(path) == (REPAIRED_SHA256 if repaired else BUILD_SHA256)[arm], "archived build manifest changed")
        record = json.loads(path.read_bytes())
        modes = {"stage", "ordinary"} if arm == "A" else {"ordinary"}
        require(record["go"] == tile.prior.VERSION and record["revision"] == (tile.BASE if arm == "A" else candidate)
                and set(record["compiled"]) == set(record["binaries"]) == modes, "unexpected build")
        require(all(HASH.fullmatch(h) for data in ("compiled", "binaries", "sources") for h in record[data].values())
                and {"go.mod", "go.sum", "cmd/monolith/monolith.go"} <= record["sources"].keys(), "invalid build digest")
        identities[arm] = record
    if phase == "pairs":
        for key in ("binaries", "compiled"):
            require(identities["A"][key]["ordinary"] != identities["B"][key]["ordinary"], "identical timing builds")
        require(identities["A"]["sources"] != identities["B"]["sources"], "identical production sources")
    return {a: tile.probe.sha(builds / (a + ".json")) for a in arms}


def stage_parts(r):
    stages = r["stages"]
    require(set(stages) == set(CALLS) and all(stages[k]["calls"] == n and
            whole(stages[k]["elapsed_ns"], 1) for k, n in CALLS.items()), "unexpected release stage count")
    parts = {k: stages[k]["elapsed_ns"] for k in CALLS}
    parts["residual"] = r["tile_ns"] - sum(parts.values())
    require(parts["residual"] >= 0, "overlapping stage durations")
    return parts


def diagnose(samples):
    require(len(samples) == 4, "missing diagnostic tiles")
    ns = [stage_parts(r) for r in samples]
    shares = {k: median(Fraction(p[k], r["tile_ns"]) for p, r in zip(ns, samples)) for k in ns[0]}
    attention = shares["attention"]
    selected = attention >= Fraction(3, 10) and all(attention > v for k, v in shares.items() if k != "attention")
    return dict(attention_selected=selected, stage_calls=CALLS, median_tile_ms=median(r["tile_ns"] for r in samples)/1e6,
                median_stage_ms={k: median(p[k] for p in ns)/1e6 for k in shares},
                median_stage_share={k: float(v) for k, v in shares.items()})


def comparison(pairs, key):
    ratios, controls = [], []
    times = {"A": [], "B": []}
    for order, pair in zip(tile.ORDERS, pairs, strict=True):
        a, b = pair
        t0, t1 = (r["tile_ns"] if key == "tile" else sum(r["decode"]["ns"]) for r in (a, b))
        ratio = Fraction(t1, t0)
        if order[0] == order[1]:
            controls.append(abs(ratio - 1))
        else:
            times[order[0]].append(t0)
            times[order[1]].append(t1)
            ratios.append(ratio if order == "AB" else 1 / ratio)
    middle = median(ratios)
    wins = sum(r < 1 for r in ratios)
    passed = middle <= Fraction(105, 100) if key == "decode" else middle <= Fraction(98, 100) and wins >= 3
    return dict(passed=passed, mixed_ratios=list(map(float, ratios)), wins=wins, median_ratio=float(middle),
                same_arm_absolute_change=list(map(float, controls)), same_arm_median_absolute_change=float(median(controls)),
                mixed_median_ms={a: median(ts)/1e6 for a, ts in times.items()})


def interrupted_end(archive, builds, previous_end):
    first = archive / "attempt1"
    journal = first / "pairs.jsonl"
    require(tile.probe.sha(journal) == "8d26228dad8ced6c34354fd33862311ca757fd9fee7b27d3f1418ea9ec443389" and
            tile.probe.sha(first / "pairs-A.log") == "6ccf89c91ae436684291eecc3ea21ebc0b9f45fb6f44db27f6baf0b7b01e7732"
            and (first / "pairs-B.log").read_bytes() == b"", "interrupted attempt artifacts changed")
    stream = Stream(journal, previous_end)
    stream.take("start", phase="pairs", cpu="Apple M4", go=tile.prior.VERSION, inputs=tile.inputs(),
                manifests=identities(builds, "pairs", CANDIDATE), files=tile.prior.MODEL["files"])
    for arm in "AB":
        stream.take("ready", arm=arm)
    for arm in "AB":
        for event in ("prepare", "warm"):
            stream.take(event, arm=arm, sessions=1, pair=-1, slot=0)
    require(stream.i == len(stream.rows), "interrupted attempt contains scored observations")
    return stream.last


def score(phase, archive, builds, candidate=CANDIDATE, previous=None):
    require(phase in ("diagnosis", "pairs"), "unknown phase")
    if phase == "pairs" and previous is None:
        previous = score("diagnosis", archive, builds)
    previous_end = previous["end_ns"] if previous else -1
    if phase == "pairs":
        previous_end = interrupted_end(archive, builds, previous_end)
    stream = Stream(archive / (phase + ".jsonl"), previous_end)
    expected_inputs = tile.inputs() if phase == "diagnosis" else tile_v2.inputs()
    manifests = identities(builds if phase == "diagnosis" else builds / "ordinary", phase, candidate, repaired=phase == "pairs")
    stream.take("start", phase=phase, cpu="Apple M4", go=tile.prior.VERSION, inputs=expected_inputs,
                manifests=manifests, files=tile.prior.MODEL["files"])
    pids = set()
    for arm in manifests:
        r = stream.take("ready", arm=arm)["reply"]
        # This inherited flag refers to the #107 decode hook. Our stage build
        # instead wraps the production prefill sites and records their call counts.
        require(r["ready"] is True and r["instrumented"] is False and r["format"] == "f16" and
                r["workers"] == 4 and r["shape"] == [24, 896, 14, 2, 64] and whole(r["pid"], 1) and
                r["pid"] not in pids, "incorrect resident identity")
        pids.add(r["pid"])
    prepared, decoded = anchors()
    pref = dict(previous["prefix_signatures"]) if previous else {}
    endpoints = dict(previous["tile_signatures"]) if previous else {}
    diagnostics, pairs = [], {}
    exact = True
    for event, arm, sessions, i, j in tile.schedule(phase):
        r = stream.take(event, arm=arm, sessions=sessions, pair=i, slot=j)["reply"]
        cell = str(sessions)
        if event == "prepare":
            require(r["sessions"] == sessions and r["prefix"] == 4064 and r["positions"] == [4064]*sessions and
                    all(HASH.fullmatch(r[k]) for k in PREFIX_KEYS[:-1]) and whole(r["prefill_ns"], 1) and
                    r["cumulative_prefill_ns"] == r["prefill_ns"], "invalid prepared prefix")
            value = {k: r[k] for k in PREFIX_KEYS}
            exact &= pref.setdefault(cell, value) == value
            continue
        require(whole(r["tile_ns"], 1) and all(HASH.fullmatch(r[k]) for k in ("kv_sha256", "logits_sha256"))
                and r["positions"] == [4096]*sessions and whole(r["kv_bytes"], 1) and
                len(r["ids"]) == sessions and all(whole(x) and x < 151936 for x in r["ids"]), "invalid tile")
        endpoint = {k: r[k] for k in TILE_KEYS}
        exact &= (endpoints.setdefault(cell, endpoint) == endpoint and
                  endpoint["ids"] == decoded[sessions]["ids"][0] and
                  endpoint["kv_sha256"] == prepared[sessions]["kv_sha256"] and
                  endpoint["logits_sha256"] == prepared[sessions]["first_logits_sha256"] and
                  endpoint["kv_bytes"] == sessions * 4096 * 24 * 2 * 64 * 2 * 2)
        if phase == "diagnosis":
            stage_parts(r)
            if event == "diagnostic":
                diagnostics.append(r)
        else:
            require("stages" not in r, "stage instrumentation in ordinary timing")
            sig = signature(r["decode"], sessions, 4096)
            exact &= sig == decoded[sessions] and sig["logits"][0] == r["logits_sha256"] and sig["ids"][0] == r["ids"]
            if event == "timed":
                pairs.setdefault(cell, [[] for _ in tile.ORDERS])[i].append(r)
    for arm in manifests:
        require(stream.take("exit", arm=arm, code=0)["reply"] == {"stopped": True}, "unclean exit")
    stream.take("complete")
    require(stream.i == len(stream.rows), "data after completion")
    swaps = max(stream.swaps) - min(stream.swaps)
    pressure = min(stream.free) >= 30 and swaps == 0
    result = dict(phase=phase, exact=exact, min_free_percent=min(stream.free), swapouts_delta=swaps, memory_passed=pressure,
                  end_ns=stream.last, prefix_signatures=pref, tile_signatures=endpoints, manifests=manifests,
                  journal_sha256=tile.probe.sha(archive / (phase + ".jsonl")))
    if phase == "diagnosis":
        result.update(diagnose(diagnostics))
        result["passed"] = exact and pressure and result["attention_selected"]
    else:
        result["cells"] = {c: {k: comparison(p, k) for k in ("tile", "decode")} for c, p in pairs.items()}
        result["passed"] = (previous["passed"] and exact and pressure and
                            all(v["passed"] for cell in result["cells"].values() for v in cell.values()))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("diagnosis", "pairs"))
    p.add_argument("archive", type=Path)
    p.add_argument("--builds", type=Path, help="defaults to the journal directory")
    p.add_argument("--candidate", help="full candidate revision (defaults to the frozen commit)")
    a = p.parse_args()
    builds = a.builds or a.archive
    diagnosis = score("diagnosis", a.archive, builds)
    result = diagnosis if a.phase == "diagnosis" else score("pairs", a.archive, builds, a.candidate or CANDIDATE, diagnosis)
    print(json.dumps(result, indent=2))
