#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Determine which runtime the archived ordinary HTTP streams support."""
import argparse
import json
from pathlib import Path

from replay import score_phase
import stream8

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def decide(folder=HERE):
    long = score_phase(folder / "long", "long")
    if long != read(folder / "long/result.json"):
        raise ValueError("published long result differs from raw streams")
    controls_dir = folder / "controls"
    if long["passed"] and long["parity"]:
        controls = score_phase(controls_dir, "controls")
        if controls != read(controls_dir / "result.json"):
            raise ValueError("published short and single-session result differs from raw streams")
        if long["complete_ns"] >= controls["start_ns"]:
            raise ValueError("controls overlap the long phase")
        shared = long["outputs"].keys() & controls["outputs"].keys()
        if shared != {"8:0", "4096:0"} or any(long["outputs"][k] != controls["outputs"][k] for k in shared):
            raise ValueError("streams for the same input differ across phases")
        passed = controls["parity"] and controls["passed"]
    elif controls_dir.exists():
        raise ValueError("unexpected conditionally gated controls")
    else:
        passed = None

    return {
        "long_passed": long["passed"] and long["parity"],
        "controls_passed": passed,
        "shipped_http_arm": "B" if passed is True else "A",
    }


def verify(ref):
    decision = decide()
    if decision != read(HERE / "decision.json"):
        raise ValueError("published release decision disagrees with replay")
    arm = decision["shipped_http_arm"]
    build = stream8.freeze_expected()["arms"][arm]
    return f"{stream8.http.verify(ref, build)} matches HTTP arm {arm} ({build['revision']})"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref")
    print(verify(parser.parse_args().ref))
