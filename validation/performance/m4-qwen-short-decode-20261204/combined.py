#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reuse the frozen Qwen comparisons for QKV plus Gate/Up."""
import argparse
import importlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CANDIDATE = HERE / "combined.json"
REVISION = json.loads(CANDIDATE.read_bytes())["revision"]


def driver(phase):
    comparison = importlib.import_module({"fixed":"fixed","http":"confirmation"}[phase])
    comparison.CANDIDATE = REVISION
    if phase == "http":
        comparison.ARM_FILE = HERE / "combined-arm.json"
        comparison.CANDIDATE_FILE = CANDIDATE
    return comparison


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("fixed","http"))
    actions = p.add_subparsers(dest="action",required=True)
    prep, live, offline = [actions.add_parser(c) for c in ("build","run","score")]
    prep.add_argument("builds",type=Path)
    for name in ("snapshot","builds","out"):
        live.add_argument(name,type=Path)
    offline.add_argument("out",type=Path)
    a = p.parse_args()
    comparison = driver(a.phase)
    if a.action == "build":
        builds = a.builds.resolve()
        if a.phase == "http" and comparison.ARM_FILE.exists():
            expected = comparison.configure()
            comparison.http.build("B", REVISION, builds)
            manifest = json.loads((builds / "B/http-build.json").read_bytes())
            comparison.require(manifest == expected, "rebuilt executable differs from frozen HTTP manifest")
        else:
            comparison.build(REVISION, builds)
    elif a.action == "run":
        comparison.run(a.snapshot.resolve(),a.builds.resolve(),a.out.resolve())
    else:
        print(json.dumps(comparison.score(a.out.resolve()),indent=2))
