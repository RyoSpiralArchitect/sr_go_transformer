#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Rebuild, collect and replay the Down-only resident comparison."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-worker-wake-20261202"
sys.path.insert(0, str(PRIOR))
from barrier import journal_path
from score import score
from trial import probe, run
from replay import summarize_rounds

SPEC_SHA = "83409452039f97353d478be7c4fdad913bd869a11001d16342cda9d86bc5d21c"
BUILDS_SHA = "6fb25a18b889e8f220f9a01ed6b0b37484795250f6f4815f6be566b1df6533bf"
SPEC = json.loads((HERE / "protocol.json").read_bytes())


def design():
    if (
        probe.sha(HERE / "protocol.json") != SPEC_SHA
        or probe.sha(PRIOR / "protocol.json") != SPEC["parent_protocol_sha256"]
        or probe.sha(PRIOR / "builds.json") != SPEC["parent_builds_sha256"]
    ):
        raise ValueError("protocol or parent fixture changed")


def sources(fixture, ref):
    original = json.loads((PRIOR / "builds.json").read_bytes())["A"]["sources"]
    files = {name: (fixture / name).read_bytes() for name in original}
    if probe.digests(files) != original:
        raise ValueError("supply the archived reference resident fixture")
    prod = {k: v for k, v in probe.sources({"runtime": ref}).items() if not k.endswith("_test.go")}
    if prod.keys() != {k for k in files if not k.endswith("_test.go")}:
        raise ValueError("production source set differs from the fixture")
    return dict(files, **prod)


def compile_files(files, work, go, env):
    (work / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (work / name).write_bytes(data)
    binary = work / "resident.test"
    subprocess.run([go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                   cwd=work, env=env, check=True)
    return dict(sources=probe.digests(files), binary=probe.sha(binary))


def build(fixture, out, go):
    design()
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("unexpected compiler")
    result = {}
    for arm, ref in (("A", SPEC["base"]), ("B", SPEC["candidate"])):
        result[arm] = dict(revision=ref, **compile_files(sources(fixture, ref), out / arm, go, env))
    original = json.loads((PRIOR / "builds.json").read_bytes())["A"]
    if result["A"]["binary"] != original["binary"] or result["A"]["sources"] != original["sources"]:
        raise ValueError("release executable differs")
    (out / "builds.json").write_text(json.dumps(result, indent=2) + "\n")


def collect(models, builds, out):
    design()
    if probe.sha(HERE / "builds.json") != BUILDS_SHA:
        raise ValueError("unexpected ordinary builds")
    for name, model in SPEC["order"]:
        run(model, models[model], builds, out / name, False, archive=HERE,
            candidate_executor_bytes=SPEC["candidate_executor_bytes"])
    record_collection(out)


def record_collection(directory):
    # Read times from the original Darwin journals before copying them to Git.
    records = []
    for name, _ in SPEC["order"]:
        path = directory / name / "events.jsonl"
        stat = path.stat()
        records.append(dict(block=name, sha256=probe.sha(path), created_ns=round(stat.st_birthtime * 1e9),
                            last_write_ns=stat.st_mtime_ns))
    with (directory / "collection.json").open("x") as out:
        out.write(json.dumps(records, indent=2) + "\n")


def verify_collection(directory, blocks):
    records = json.loads((directory / "collection.json").read_bytes())
    if len(records) != len(SPEC["order"]):
        raise ValueError("incomplete collection chronology")
    end = 0
    for (name, _), record in zip(SPEC["order"], records):
        if (record["block"] != name or record["sha256"] != blocks[name]["journal_sha256"]
            or type(record["created_ns"]) is not int or type(record["last_write_ns"]) is not int
            or not end < record["created_ns"] <= record["last_write_ns"]):
            raise ValueError("collection order, time window or journal identity differs")
        end = record["last_write_ns"]


def target_rounds(path, first_wave, seen_replays):
    # score() validates every field, position, signature, duration and sample count first.
    times = defaultdict(Counter)
    for event in map(json.loads, path.read_bytes().splitlines()):
        if event["event"] != "decode":
            continue
        durations = tuple(event["result"]["Ns"])
        key = (event["sessions"], durations)
        if key in seen_replays:
            raise ValueError("reused Llama replay timings")
        seen_replays.add(key)
        if event["sessions"] == SPEC["target_sessions"]:
            times[event["wave"] + first_wave, event["round"]][event["label"]] += sum(durations)
    return [(wave, times[wave, rnd]) for wave, rnd in sorted(times)]


def replay(directory):
    design()
    limits = SPEC["gate"]
    parent = json.loads((PRIOR / "protocol.json").read_bytes())
    blocks, target, seen_replays = {}, [], set()
    first_wave = 0
    for name, model in SPEC["order"]:
        path = journal_path(directory, name)
        block = score(model, path, archive=HERE, protocol_sha=SPEC_SHA, builds_sha=BUILDS_SHA,
                      candidate_executor_bytes=SPEC["candidate_executor_bytes"])
        block.pop("passed")
        for session, case in block["sessions"].items():
            case.pop("checks")
            case.pop("passed")
            checks = dict(
                exact_memory=(block["min_free_percent"] >= limits["min_free_percent"]
                              and block["new_swapouts"] <= limits["max_new_swapouts"]),
                equal_allocations=case["median_allocations"]["A"] == case["median_allocations"]["B"],
                equal_bytes=case["median_allocated_bytes"]["A"] == case["median_allocated_bytes"]["B"],
            )
            if model == SPEC["target"] and int(session) == SPEC["target_sessions"]:
                target.extend(target_rounds(path, first_wave, seen_replays))
                first_wave += len(parent["waves"])
            else:
                checks["control_median"] = case["median_paired_time_ratio"] <= limits["control_max_median_ratio"]
                checks["control_waves"] = max(case["wave_ratios"]) <= limits["control_max_wave_ratio"]
            case["checks"] = checks
        blocks[name] = block
    verify_collection(directory, blocks)
    rule = dict(max_median_time_ratio=limits["target_max_median_ratio"],
                min_faster_rounds=limits["target_min_faster_rounds"],
                min_rounds_both_candidate_samples_beat_both_controls=limits["target_min_separated_rounds"],
                max_wave_time_ratio_exclusive=limits["target_max_wave_ratio_exclusive"])
    combined = summarize_rounds(target, SPEC["target_sessions"], dict(parent, limits=rule))
    guards = all(all(case["checks"].values()) for block in blocks.values() for case in block["sessions"].values())
    return dict(blocks=blocks, target=combined, resident_passed=combined["passed"] and guards)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    for name in ("fixture", "out"):
        b.add_argument(name, type=Path)
    b.add_argument("--go", default="go")
    r = sub.add_parser("run")
    for name in ("llama", "qwen", "gpt", "builds", "out"):
        r.add_argument(name, type=Path)
    capture = sub.add_parser("record", help="seal completed original Darwin journal files")
    capture.add_argument("directory", type=Path)
    s = sub.add_parser("score")
    s.add_argument("--directory", type=Path, default=HERE)
    a = p.parse_args()
    if a.action == "build":
        build(a.fixture.resolve(), a.out.resolve(), a.go)
    elif a.action == "record":
        record_collection(a.directory)
    elif a.action == "run":
        collect({"llama32-3b": a.llama, "qwen25": a.qwen, "gpt2": a.gpt}, a.builds.resolve(), a.out.resolve())
    else:
        print(json.dumps(replay(a.directory), indent=2, allow_nan=False))
