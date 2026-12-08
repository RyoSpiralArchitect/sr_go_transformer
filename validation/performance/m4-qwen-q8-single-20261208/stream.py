#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Measure the pinned Q8-head route through ordinary eight-token HTTP streams."""
import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-qwen-http8-20261204"
sys.path.insert(0, str(PREVIOUS))
import replay
import stream8

http = stream8.http
probe, require = stream8.probe, stream8.require
REVISIONS = dict(zip("AB", (json.loads((HERE / "candidate.json").read_bytes())[key]
                            for key in ("baseline", "candidate"))))
ORIGINAL_FREEZE = stream8.freeze_expected()
ORIGINAL_INPUTS = stream8.inputs
REFERENCE = PREVIOUS / "controls/result.json"
BUILDS = HERE / "http-builds.json"
ORDERS = (("AB", "AB"), ("BA", "BA"), ("AB", "BA"), ("BA", "AB"))
CELLS = ((128, 1), (1024, 1))
HANDOFF = Fraction(49, 50)


def manifests(builds):
    return {a: json.loads((builds / a / "http-build.json").read_bytes()) for a in "AB"}


def build(builds):
    http.SPEC["revisions"] = REVISIONS
    for a, revision in REVISIONS.items():
        http.build(a, revision, builds)
    actual = manifests(builds)
    if BUILDS.exists():
        require(json.loads(BUILDS.read_bytes()) == actual, "rebuild differs from the frozen binaries")
    else:
        http.write_new(BUILDS, actual)


def configure():
    records = json.loads(BUILDS.read_bytes())
    require({a: records[a]["revision"] for a in "AB"} == REVISIONS, "build revisions differ")
    http.SPEC["revisions"] = REVISIONS
    http.SPEC["build_record_sha256"] = {
        a: sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        for a, record in records.items()
    }

    def inputs():
        paths = (Path(__file__), HERE / "candidate.json", BUILDS, REFERENCE, PREVIOUS / "replay.py")
        return {**ORIGINAL_INPUTS(), **{str(p.relative_to(http.ROOT)): probe.sha(p) for p in paths}}

    stream8.inputs = inputs
    stream8.freeze_expected = lambda: {**ORIGINAL_FREEZE, "arms": records, "inputs": inputs()}
    stream8.schedule = lambda phase: ((i, launch, measure, CELLS)
                                      for i, (launch, measure) in enumerate(ORDERS))
    replay.PHASE_CELLS["controls"] = set(CELLS)


def score(out):
    configure()
    grade = replay.score_phase(out, "controls")
    expected = json.loads(REFERENCE.read_bytes())["outputs"]
    require(all(output == expected[key] for key, output in grade["outputs"].items()),
            "complete HTTP output differs from #111")
    check = grade["cells"]["1024x1"]["first_to_eighth"]["slowest"]
    ratios = [Fraction(value) for value in check["ratios"]]
    # Each measurement order must improve in its two paired observations.
    paired_by_order = {}
    for order in ("AB", "BA"):
        paired_by_order[order] = [
            ratio for (_, measured), ratio in zip(ORDERS, ratios) if order == measured
        ]
    order_medians = {key: str((values[0] + values[1]) / 2)
                     for key, values in paired_by_order.items()}
    passes = (grade["passed"] and Fraction(check["median_ratio"]) <= HANDOFF and check["wins"] >= 3
              and all(Fraction(value) <= 1 for value in order_medians.values()))
    return {**grade, "ordinary_controls_passed": grade["passed"], "passed": passes,
            "matches_http8_outputs": True, "decode_order_medians": order_medians}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    b, live, replay_cmd = [actions.add_parser(k) for k in ("build", "run", "score")]
    b.add_argument("builds", type=Path)
    for name in ("snapshot", "builds", "out"):
        live.add_argument(name, type=Path)
    replay_cmd.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.action == "build":
        build(args.builds.resolve())
    elif args.action == "run":
        configure()
        stream8.collect("controls", args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
    else:
        print(json.dumps(score(args.out.resolve()), indent=2))
