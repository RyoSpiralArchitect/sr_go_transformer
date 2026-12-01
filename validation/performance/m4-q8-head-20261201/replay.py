#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the complete M4 schedule and score the frozen per-model comparisons."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
from statistics import median

HERE = Path(__file__).resolve().parent
MANIFEST_SHA = "9611e0a779445da0f882d4e395d0666abb2b0b4325241d2cd9007207c8e0e887"


SHAPES = {"llama32-3b": [128256, 3072], "qwen25": [151936, 896], "gpt2": [50257, 768]}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_signature(sig, n, pos, steps, vocab):
    if (
        any(not re.fullmatch("[0-9a-f]{64}", sig[k]) for k in ("Logits", "KV"))
        or any(type(sig[k]) is not int or sig[k] <= 0 for k in ("Workspace", "KVBytes"))
        or sig["Positions"] != [pos] * n
        or len(sig["IDs"]) != steps
        or any(
            len(row) != n or any(type(t) is not int or not 0 <= t < vocab for t in row)
            for row in sig["IDs"]
        )
    ):
        raise ValueError("invalid output signature")


def summarize_rounds(rounds, n, spec):
    steps = spec["steps"] * spec["replays_per_sample"]
    elapsed, repeat = defaultdict(list), defaultdict(list)
    waves = defaultdict(list)
    separated = 0
    for wave, values in rounds:
        for arm in "AB":
            elapsed[arm].append((values[arm] + values[arm.lower()]) / 2)
            repeat[arm].append(values[arm.lower()] / values[arm])
        waves[wave].append(elapsed["B"][-1] / elapsed["A"][-1])
        separated += max(values["B"], values["b"]) < min(values["A"], values["a"])
    effects = [v for block in waves.values() for v in block]
    ratios = [median(block) for block in waves.values()]
    limits = spec["limits"]
    wins = sum(r < 1 for r in effects)
    return dict(
        exact_replays=len(rounds) * 4 * spec["replays_per_sample"],
        aggregate_tok_s={a: median(n * steps * 1e9 / t for t in elapsed[a]) for a in "AB"},
        median_paired_time_ratio=median(effects),
        wave_ratios=ratios,
        wins=wins,
        separated_rounds=separated,
        repeat={
            a: dict(median_ratio=median(xs), median_abs_from_one=median(abs(x - 1) for x in xs))
            for a, xs in repeat.items()
        },
        passed=(
            median(effects) <= limits["max_median_time_ratio"]
            and wins >= limits["min_faster_rounds"]
            and max(ratios) < limits["max_wave_time_ratio_exclusive"]
            and separated >= limits["min_rounds_both_candidate_samples_beat_both_controls"]
        ),
    )


def assess(path, model):
    specfile, manifestfile = HERE / "protocol.json", HERE / "manifest.json"
    if sha(manifestfile) != MANIFEST_SHA:
        raise ValueError("build manifest changed")
    manifest, spec = json.loads(manifestfile.read_bytes()), json.loads(specfile.read_bytes())
    if model == "gpt2":
        patch_file = HERE / "gpt2-fixture.json"
        if sha(patch_file) != "b10da27083f3c1dc47f0d62307a15cfb24c2d93b5c295b71f8dfc2074c06997d":
            raise ValueError("GPT-2 fixture identity changed")
        patch = json.loads(patch_file.read_bytes())
        if sha(HERE / "gpt2_context.py") != patch["script_sha256"] or patch["context"] != 1024:
            raise ValueError("unexpected GPT-2 context correction")
        for arm, fixed in patch["builds"].items():
            identity = manifest["builds"][arm]
            identity["sources"][patch["fixture"]] = fixed["fixture_sha256"]
            identity["sources"][patch["observer"]] = fixed["observer_sha256"]
            identity["sha256"] = fixed["binary_sha256"]
    key = str(specfile.relative_to(HERE.parents[2]))
    if sha(specfile) != manifest["inputs"][key]:
        raise ValueError("protocol changed")
    rows = iter(map(json.loads, path.read_bytes().splitlines()))
    memory = []

    def take(event, **fields):
        row = next(rows, {})
        if row.get("event") != event or any(row.get(k) != v for k, v in fields.items()):
            raise ValueError(f"expected {event} {fields}")
        if event in ("start", "ready", "warm", "round_end", "complete"):
            m = row["memory"]
            if (
                type(m["free_percent"]) is not int
                or not 0 <= m["free_percent"] <= 100
                or type(m["swapouts"]) is not int
                or m["swapouts"] < 0
                or memory
                and m["swapouts"] < memory[-1]["swapouts"]
            ):
                raise ValueError("invalid host memory")
            memory.append(m)
        return row

    take(
        "start",
        model=model,
        cpu=spec["cpu"],
        inputs=manifest["inputs"],
        builds=manifest["builds"],
        **manifest["models"][model],
    )
    warm, rounds, profiles, rss = {}, defaultdict(list), {}, []
    allocations = defaultdict(lambda: defaultdict(list))
    allocated = defaultdict(lambda: defaultdict(list))
    ready = None
    for wave, design in enumerate(spec["waves"]):
        for arm in design["load"]:
            info = take("ready", wave=wave, arm=arm)["result"]
            conf = info["ready"]["config"]
            vocab, dim = conf["vocab"], conf["dim"]
            if (
                info["native_q8"] is not (arm == "B")
                or info["q8_output"] is not True
                or info["head_shape"] != [vocab, dim]
                or [vocab, dim] != SHAPES[model]
                or conf["context"] != (1024 if model == "gpt2" else 2048)
                or info["ready"]["weight_format"] != spec["weights"]
                or info["routing"] != {"attention": 0, "ffn": 0, "total": 0}
            ):
                raise ValueError("output format, native registration or Q4 selection differs")
            common = {k: v for k, v in info.items() if k != "native_q8"}
            if ready is not None and common != ready:
                raise ValueError("model, prompts or executor differ")
            ready = common
        for n in design["sessions"]:
            for arm in design["load"]:
                value = take("warm", wave=wave, arm=arm, sessions=n)["result"]
                check_signature(value["checkpoint"], n, spec["prefix"], 1, vocab)
                check_signature(
                    value["decode"], n, spec["prefix"] + spec["steps"], spec["steps"] + 1, vocab
                )
                if value["prefill"] is not None or value != warm.setdefault(n, value):
                    raise ValueError("checkpoint or warm decode differs")
            for rnd, order in enumerate(design["orders"]):
                fields = dict(wave=wave, sessions=n, round=rnd)
                times = defaultdict(int)
                for label in order if n == 1 else order[::-1]:
                    for repeat in range(spec["replays_per_sample"]):
                        sample = take("decode", label=label, repeat=repeat, **fields)["result"]
                        if sample["Signature"] != warm[n]["decode"]:
                            raise ValueError("decode signature differs")
                        ns = sample["Ns"]
                        if (
                            len(ns) != spec["steps"]
                            or any(type(t) is not int or t <= 0 for t in ns)
                            or any(
                                type(sample[k]) is not int or sample[k] < 0
                                for k in ("Allocations", "Allocated")
                            )
                        ):
                            raise ValueError("invalid timed sample")
                        times[label] += sum(ns)
                        allocations[n][label.upper()].append(sample["Allocations"])
                        allocated[n][label.upper()].append(sample["Allocated"])
                take("round_end", **fields)
                rounds[n].append((wave, times))
        if model == "llama32-3b" and wave == len(spec["waves"]) - 1:
            for n in design["sessions"]:
                for arm in "AB":
                    digest = take("profile", sessions=n, arm=arm)["sha256"]
                    if not re.fullmatch("[0-9a-f]{64}", digest):
                        raise ValueError("invalid profile digest")
                    profiles[f"{arm}-{n}"] = digest
        sizes = {arm: take("stopped", wave=wave, arm=arm)["rss_kib"] for arm in design["load"]}
        if any(type(k) is not int or k <= 0 for k in sizes.values()):
            raise ValueError("invalid RSS")
        rss.append(sizes)
    take("complete")
    end = object()
    if next(rows, end) is not end:
        raise ValueError("trailing events")
    cases = {str(n): summarize_rounds(arm, n, spec) for n, arm in sorted(rounds.items())}
    for n in rounds:
        cases[str(n)]["median_allocations_per_replay"] = {a: median(allocations[n][a]) for a in "AB"}
        cases[str(n)]["median_allocated_bytes_per_replay"] = {a: median(allocated[n][a]) for a in "AB"}
    minimum = min(m["free_percent"] for m in memory)
    swaps = memory[-1]["swapouts"] - memory[0]["swapouts"]
    return dict(
        events_sha256=sha(path),
        sessions=cases,
        head_shape=ready["head_shape"],
        rss_after_cases_kib=rss,
        min_free_percent=minimum,
        new_swapouts=swaps,
        profile_sha256=profiles,
        passed=all(c["passed"] for c in cases.values())
        and minimum >= spec["limits"]["min_free_percent"]
        and swaps <= spec["limits"]["max_new_swapouts"],
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model")
    cli.add_argument("journal", type=Path)
    args = cli.parse_args()
    print(json.dumps(assess(args.journal, args.model), indent=2, allow_nan=False))
