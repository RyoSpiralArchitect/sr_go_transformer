# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the Qwen eight-output Q4 evidence against its release tree."""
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


def replay(folder, driver, *args):
    result = json.loads(subprocess.check_output(
        [sys.executable, "-B", "-S", HERE / driver, *args, "score", HERE / folder]))
    if result != read(HERE / folder / "result.json"):
        raise ValueError(f"{folder} does not match the archived score")
    return result


def decide():
    fixed = replay("fixed", "compare.py", "fixed")
    diagnostic = replay("diagnostic", "diagnose.py")
    first = (HERE / "diagnostic/placement.jsonl").read_bytes().splitlines()[0]
    if fixed["end_ns"] >= json.loads(first)["time_ns"]:
        raise ValueError("diagnostic overlaps the ordinary screen")
    ordinary = None
    if fixed["passed"]:
        ordinary = replay("http", "compare.py", "http")
        if fixed["end_ns"] >= ordinary["start_ns"]:
            raise ValueError("timed phases overlap")
        manifests = read(HERE / "http-builds.json")
        for arm in "AB":
            fixed_build = read(HERE / "fixed" / f"{arm}.json")
            prod = {k: v for k, v in fixed_build["sources"].items() if not k.endswith("_test.go")}
            if fixed_build["revision"] != manifests[arm]["revision"] or prod != manifests[arm]["sources"]:
                raise ValueError("fixed and ordinary source identity differs")
    elif (HERE / "http").exists():
        raise ValueError("ordinary HTTP requires a passing fixed-KV screen")
    passed = ordinary["passed"] if ordinary is not None else None
    return dict(diagnostic_exact=diagnostic["exact"], fixed_passed=fixed["passed"], ordinary_passed=passed,
                selected="B" if passed else "A")


def check(ref):
    decision = decide()
    if decision != read(HERE / "decision.json"):
        raise ValueError("published release decision differs")
    arm = decision["selected"]
    if arm == "A":
        manifest = read(HERE.parent / "m4-qwen-q8-single-20261208/http-builds.json")["B"]
    else:
        manifest = read(HERE / "http-builds.json")["B"]
    return f"{verify(ref, manifest)} matches arm {arm}"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("revision")
    print(check(cli.parse_args().revision))
