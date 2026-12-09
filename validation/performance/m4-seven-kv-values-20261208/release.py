# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the value-pass measurements and verify the chosen production tree."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-q8-head-single-20261202"))
from verify_release import verify


def read(name):
    return json.loads((HERE / name).read_bytes())


def replay(kind):
    result = json.loads(subprocess.check_output(
        [sys.executable, "-B", "-S", HERE / "compare.py", kind, "score", HERE / kind]
    ))
    if result != read(f"{kind}/result.json"):
        raise ValueError(f"{kind} does not match the archived score")
    return result


def decide():
    fixed = replay("fixed")
    http_passed = None
    if fixed["passed"]:
        ordinary = replay("http")
        if fixed["end_ns"] >= ordinary["start_ns"]:
            raise ValueError("timed phases overlap")
        manifests = read("http-builds.json")
        for arm, ordinary_build in manifests.items():
            fixed_build = read(f"fixed/{arm}.json")
            production = {name: digest for name, digest in fixed_build["sources"].items()
                          if not name.endswith("_test.go")}
            if fixed_build["revision"] != ordinary_build["revision"] or production != ordinary_build["sources"]:
                raise ValueError(f"fixed and HTTP source identity differs for arm {arm}")
        http_passed = ordinary["passed"]
    elif (HERE / "http").exists() or (HERE / "http-builds.json").exists():
        raise ValueError("ordinary HTTP requires a passing fixed-KV screen")
    return dict(fixed_passed=fixed["passed"], ordinary_passed=http_passed, selected="B" if http_passed else "A")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("revision")
    ref = cli.parse_args().revision
    decision = decide()
    if decision != read("decision.json"):
        raise ValueError("published release decision differs")
    arm = decision["selected"]
    print(f"{verify(ref, read(f'fixed/{arm}.json'))} matches arm {arm}")
