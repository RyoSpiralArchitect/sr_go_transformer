#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the ordinary runtime shipped when this study is first published."""
import argparse
import json
from pathlib import Path
import sys

from replay import score

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-q8-head-single-20261202"))
from verify_release import verify


def check(ref):
    result = score(HERE, HERE)
    decision = json.loads((HERE / "decision.json").read_bytes())
    if result != json.loads((HERE / "results.json").read_bytes()):
        raise ValueError("published results differ from replay")
    if decision != {"passed": result["passed"], "shipped": result["selected"]}:
        raise ValueError("published decision differs from replay")
    arm = decision["shipped"]
    manifest = json.loads((HERE / (arm + ".json")).read_bytes())
    revision = verify(ref, {"sources": manifest["production"]})
    return f"{revision} matches ordinary arm {arm} ({manifest['revision']})"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref")
    print(check(parser.parse_args().ref))
