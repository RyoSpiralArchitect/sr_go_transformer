#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the frozen Qwen timing study and verify the selected release tree."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-q8-head-single-20261202"))
from verify_release import verify


def read(path):
    return json.loads(path.read_bytes())


def phase(driver, name):
    folder = HERE / name
    fresh = json.loads(subprocess.check_output(
        [sys.executable, "-B", "-S", HERE / driver, "score", folder]
    ))
    if fresh != read(folder / "result.json"):
        raise ValueError(f"archived {name} result differs")
    return fresh


def check_routes(fixed):
    # The instrumented runs have independent binaries and reusable snapshots.
    from route import expected_steps
    from fixed import cells, probe
    witness = read(HERE / "witness.json")
    if (witness["driver_sha256"] != probe.sha(HERE / "route.py") or
        witness["fixed_journal_sha256"] != fixed["journal_sha256"] or
        witness["min_free_percent"] < 30 or witness["new_swapouts"] != 0):
        raise ValueError("route witness does not bind the fixed-KV run")
    for arm in "AB":
        manifest = read(HERE / "fixed" / f"{arm}.json")
        diagnostic = witness["diagnostics"][arm]
        if (diagnostic["revision"] != manifest["revision"] or
            diagnostic["measured_binary_sha256"] != manifest["binary_sha256"] or
            diagnostic["diagnostic_binary_sha256"] == manifest["binary_sha256"]):
            raise ValueError(f"route witness build differs for {arm}")
    for name, sessions, _, _, signature, _, snapshot in cells():
        cell = witness["cells"][name]
        if (cell["snapshot_sha256"] != snapshot or cell["signature"] != signature or
            cell["arms"] != {arm: expected_steps(arm, sessions) for arm in "AB"}):
            raise ValueError(f"incorrect observed native route for {name}")


def decide():
    fixed = phase("fixed.py", "fixed")
    check_routes(fixed)
    http_builds = read(HERE / "http-builds.json")
    for arm, record in http_builds.items():
        resident = read(HERE / "fixed" / f"{arm}.json")
        production = {key: digest for key, digest in resident["sources"].items()
                      if not key.endswith("_test.go")}
        if resident["revision"] != record["revision"] or production != record["sources"]:
            raise ValueError(f"fixed and ordinary {arm} production files differ")
    passed = None
    if fixed["passed"]:
        ordinary = phase("stream.py", "http")
        if fixed["end_ns"] >= ordinary["start_ns"]:
            raise ValueError("fixed-KV and ordinary runs overlap")
        if read(HERE / "http/freeze.json")["arms"] != http_builds:
            raise ValueError("ordinary executable manifest differs")
        passed = ordinary["passed"]
    elif (HERE / "http").exists():
        raise ValueError("ordinary measurements require a passing fixed-KV screen")
    return dict(fixed_passed=fixed["passed"], ordinary_passed=passed,
                selected="B" if passed is True else "A")


def check(ref):
    decision = decide()
    if decision != read(HERE / "decision.json"):
        raise ValueError("checked-in decision differs from replay")
    arm = decision["selected"]
    manifest = read(HERE / "http-builds.json")[arm]
    return f"{verify(ref, manifest)} matches HTTP arm {arm} ({manifest['revision']})"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref")
    print(check(parser.parse_args().ref))
