#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay eight-token HTTP streaming against the singleton QKV candidate."""
import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-qwen-http8-20261204"
sys.path.insert(0,str(PREVIOUS))
import replay
import stream8

http, require, probe = stream8.http, stream8.require, stream8.probe
BASE = stream8.freeze_expected()
ORIGINAL_INPUTS = stream8.inputs
WAVES = (("AB","AB"),("BA","BA"),("AB","BA"),("BA","AB"))
CELLS = ((128,1),(1024,1))
ARM_FILE = HERE/"confirmation-arm.json"
CANDIDATE_FILE = HERE/"candidate.json"
CANDIDATE = json.loads(CANDIDATE_FILE.read_bytes())["revision"]
DECODE_MAX, DECODE_WINS = Fraction(49,50), 3


def configure():
    candidate = json.loads(ARM_FILE.read_bytes())
    require(candidate["revision"] == CANDIDATE, "wrong candidate revision")
    arms = {"A":BASE["arms"]["A"],"B":candidate}
    http.SPEC["revisions"] = {a:r["revision"] for a,r in arms.items()}
    http.SPEC["build_record_sha256"] = {
        a:sha256(json.dumps(r,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        for a,r in arms.items()
    }

    def inputs():
        files = [Path(__file__),ARM_FILE,CANDIDATE_FILE,PREVIOUS/"replay.py",PREVIOUS/"controls/result.json"]
        return {**ORIGINAL_INPUTS(),**{str(f.relative_to(stream8.previous.ROOT)):probe.sha(f) for f in files}}

    stream8.inputs = inputs

    stream8.freeze_expected = lambda: {**BASE,"arms":arms,"inputs":inputs()}
    stream8.schedule = lambda phase: ((i,l,m,CELLS) for i,(l,m) in enumerate(WAVES))
    replay.PHASE_CELLS["controls"] = set(CELLS)
    return candidate


def build(revision, builds):
    require(revision == CANDIDATE, "wrong candidate revision")
    http.SPEC["revisions"] = {"A":BASE["arms"]["A"]["revision"],"B":revision}
    http.build("B",revision,builds)
    built = json.loads((builds/"B/http-build.json").read_bytes())
    require(built["revision"] == revision, "wrong candidate revision")
    http.write_new(ARM_FILE,built)


def score(out):
    configure()
    summary = replay.score_phase(out,"controls")
    old = json.loads((PREVIOUS/"controls/result.json").read_bytes())["outputs"]
    require(all(result == old[key] for key,result in summary["outputs"].items()),
            "outputs differ from #111")
    step = summary["cells"]["1024x1"]["first_to_eighth"]["slowest"]
    screen = Fraction(step["median_ratio"]) <= DECODE_MAX and step["wins"] >= DECODE_WINS
    return {**summary,"passed":summary["passed"] and screen,"ordinary_latency_checks":summary["passed"],
            "short_decode_improvement":screen,"matches_http8_outputs":True}


def run(snapshot, builds, out):
    configure()
    stream8.collect("controls",snapshot,builds,out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    actions = p.add_subparsers(dest="action",required=True)
    prep, live, offline = [actions.add_parser(c) for c in ("build","run","score")]
    prep.add_argument("revision")
    prep.add_argument("builds",type=Path)
    for name in ("snapshot","builds","out"):
        live.add_argument(name,type=Path)
    offline.add_argument("out",type=Path)
    a = p.parse_args()
    if a.action == "build":
        build(a.revision,a.builds.resolve())
    elif a.action == "run":
        run(a.snapshot.resolve(),a.builds.resolve(),a.out.resolve())
    else:
        print(json.dumps(score(a.out.resolve()),indent=2))
