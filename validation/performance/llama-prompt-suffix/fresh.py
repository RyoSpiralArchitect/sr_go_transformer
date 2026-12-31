# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Fresh M4 runs. Recheck all prior stages before starting another probe."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sys

import suffix
import mac_probe
from stagger import require

MODES = ("screen", "bits", "actor", "control")


def test_name(mode):
    return "TestPromptSuffixScreen" if mode == "screen" else "TestConcurrentStudy"


def check(mode, runs, base):
    result = suffix.diagnostic(runs["screen"], base)
    if mode == "screen":
        return result, []
    if mode == "bits":
        inputs = suffix.prefill.read(suffix.prefill.HERE / "inputs.json")
        seen, hashes = suffix.prefill.previous(base), {}
        for arm in ("D", "P"):
            suffix.va.check_run(base["actor"][arm], arm, inputs, seen, hashes)
        suffix.check_actor(runs["bits"], "bits", inputs, seen, hashes)
        return "all numerical streams match", []
    scores, misses, seen = suffix.actor(base, runs)
    if mode == "actor":
        return scores, misses
    require(mode == "control" and misses, "control requires a failed actor timing gate")
    return suffix.placebo.verify(runs["control"], seen), misses


def prior(work, mode, base):
    runs = {}
    for previous in MODES[:MODES.index(mode)]:
        runs[previous] = mac_probe.read_run(work / ("run-" + previous), test_name(previous))
        _, misses = check(previous, runs, base)
        if previous == "actor":
            require(misses, "control requires a failed actor timing gate")
    return runs


def run(work, mode):
    data, record = suffix.load()
    suffix.verify(data, record)
    base = suffix.previous()
    runs = prior(work, mode, base)
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "native Mac only")
    for flag in ("MONOLITH_Q4_FFN_NEON", "MONOLITH_Q4_FFN_AVX2", "MONOLITH_Q8_HEAD_AVX2",
                 "GOMEMLIMIT"):
        require(flag not in os.environ, "unset " + flag)
    require(os.environ["GOMAXPROCS"] == "4" and os.environ["HF_HUB_OFFLINE"] == "1",
            "expected four Ps and offline mode")
    env = dict(os.environ, CONCURRENT_INPUT=str(work / "inputs"))
    env["GATE_MODEL"] = str(Path(env["GATE_MODEL"]).resolve(strict=True))
    for file, digest in data["model"].items():
        h = sha256()
        with (Path(env["GATE_MODEL"]) / file).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(chunk)
        require(h.hexdigest() == digest, "model drift in " + file)
    binary = work / ("actor" if mode == "control" else mode) / "program.test"
    key = {"screen": "suffix", "control": "actor"}.get(mode, mode)
    require(suffix.prefill.digest(binary) == suffix.PROBES[key], "different probe build")
    if mode != "screen":
        plan = work / (mode + ".json")
        cases = suffix.placebo.schedule() if mode == "control" else suffix.stage.scenarios(mode)
        with plan.open("x") as out:
            json.dump(cases, out)
        env["CONCURRENT_PLAN"] = str(plan)
    runs[mode] = mac_probe.collect(work / ("run-" + mode), binary, test_name(mode), env)
    result, misses = check(mode, runs, base)
    print(mode, result, "actor misses", sorted(misses))
    return 3 if mode == "actor" and misses else 0


if __name__ == "__main__":
    require(len(sys.argv) == 3 and sys.argv[2] in MODES, "fresh.py WORK screen|bits|actor|control")
    sys.exit(run(Path(sys.argv[1]).resolve(), sys.argv[2]))
