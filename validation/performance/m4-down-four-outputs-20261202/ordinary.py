#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build, collect and score ordinary decoder executables after the real-input screen."""

import argparse
import json
from pathlib import Path
import time

from assess_tiles import assess, require
from measure_tiles import HERE, SPEC, SPEC_SHA, down, probe


BUILDS_SHA = "97e31aa9c82f80226649562d07d869e63c45f5dcdc7177d0733762c7da43d46e"


def build(fixture, out, go):
    down.design()
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == SPEC["go"], "unexpected Go compiler")
    builds = {}
    for arm, ref in (("A", SPEC["release"]), ("B", SPEC["candidate"])):
        builds[arm] = dict(revision=ref, **down.compile_files(down.sources(fixture, ref), out / arm, go, env))
    release = json.loads((down.HERE / "builds.json").read_bytes())["A"]
    require(all(builds["A"][k] == release[k] for k in ("sources", "binary")), "release binary or sources differ")
    (out / "builds.json").write_text(json.dumps(builds, indent=2) + "\n")


def design():
    down.design()
    require(probe.sha(HERE / "protocol.json") == SPEC_SHA and probe.sha(HERE / "builds.json") == BUILDS_SHA,
            "ordinary study identity differs")
    require([name for name, _ in down.SPEC["order"]] == SPEC["ordinary"]["blocks"], "block order differs")
    require(assess(HERE / "events.jsonl")["passed"], "real-input crossover did not qualify")


def collect(models, builds, out):
    design()
    out.mkdir(parents=True, exist_ok=False)
    with (out / "collection.jsonl").open("x", buffering=1) as log:
        for name, model in down.SPEC["order"]:
            begin = time.monotonic_ns()
            down.run(model, models[model], builds, out / name, False, archive=HERE,
                     candidate_executor_bytes=down.SPEC["candidate_executor_bytes"])
            end = time.monotonic_ns()
            print(json.dumps(dict(block=name, begin=begin, end=end, sha256=probe.sha(down.journal_path(out, name)))),
                  file=log)


def replay(directory):
    design()
    return assess_blocks(directory, HERE, SPEC_SHA, BUILDS_SHA, down.SPEC["candidate_executor_bytes"])


def assess_blocks(directory, archive, protocol_sha, builds_sha, executor_bytes):
    limits = down.SPEC["gate"]
    parent = json.loads((down.PRIOR / "protocol.json").read_bytes())
    chronology = list(map(json.loads, (directory / "collection.jsonl").read_bytes().splitlines()))
    require(len(chronology) == len(down.SPEC["order"]), "incomplete collection")
    blocks, target, seen = {}, [], set()
    first_wave = last_end = 0
    for (name, model), stamp in zip(down.SPEC["order"], chronology):
        path = down.journal_path(directory, name)
        require(stamp["block"] == name and stamp["sha256"] == probe.sha(path) and
                type(stamp["begin"]) is int and type(stamp["end"]) is int and
                last_end < stamp["begin"] < stamp["end"], "invalid block sequence, interval or digest")
        last_end = stamp["end"]
        block = down.score(model, path, archive=archive, protocol_sha=protocol_sha, builds_sha=builds_sha,
                           candidate_executor_bytes=executor_bytes)
        block.pop("passed")
        for session, case in block["sessions"].items():
            case.pop("passed")
            checks = dict(memory=block["min_free_percent"] >= limits["min_free_percent"] and
                          block["new_swapouts"] <= limits["max_new_swapouts"],
                          allocations=case["median_allocations"]["A"] == case["median_allocations"]["B"],
                          bytes=case["median_allocated_bytes"]["A"] == case["median_allocated_bytes"]["B"])
            if model == down.SPEC["target"] and int(session) == down.SPEC["target_sessions"]:
                target.extend(down.target_rounds(path, first_wave, seen))
                first_wave += len(parent["waves"])
            else:
                checks["control_median"] = case["median_paired_time_ratio"] <= limits["control_max_median_ratio"]
                checks["control_waves"] = max(case["wave_ratios"]) <= limits["control_max_wave_ratio"]
            case["checks"] = checks
        blocks[name] = block
    rule = dict(max_median_time_ratio=limits["target_max_median_ratio"],
                min_faster_rounds=limits["target_min_faster_rounds"],
                min_rounds_both_candidate_samples_beat_both_controls=limits["target_min_separated_rounds"],
                max_wave_time_ratio_exclusive=limits["target_max_wave_ratio_exclusive"])
    result = down.summarize_rounds(target, down.SPEC["target_sessions"], dict(parent, limits=rule))
    guards = all(all(case["checks"].values()) for block in blocks.values() for case in block["sessions"].values())
    return dict(blocks=blocks, target=result, controls_and_memory_passed=guards, passed=result["passed"] and guards)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    for name in ("fixture", "out"):
        b.add_argument(name, type=Path)
    b.add_argument("--go", default="go")
    r = sub.add_parser("run")
    for name in ("llama", "qwen", "gpt", "builds", "out"):
        r.add_argument(name, type=Path)
    s = sub.add_parser("score")
    s.add_argument("directory", nargs="?", type=Path, default=HERE / "ordinary")
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        collect(dict(zip(("llama32-3b", "qwen25", "gpt2"), (args.llama, args.qwen, args.gpt))),
                args.builds.resolve(), args.out.resolve())
    else:
        print(json.dumps(replay(args.directory), indent=2, allow_nan=False))
