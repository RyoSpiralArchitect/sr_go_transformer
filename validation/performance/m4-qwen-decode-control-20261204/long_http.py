#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Collect the ordinary release comparison using the frozen #108 streaming client."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PLAN_PATH = HERE / "http-plan.json"
PLAN = json.loads(PLAN_PATH.read_bytes())
OLD = ROOT / PLAN["previous_study"]
spec = importlib.util.spec_from_file_location("qwen_long_streaming_client", OLD / "http_collect.py")
http = importlib.util.module_from_spec(spec)
spec.loader.exec_module(http)

# Configure a private invocation of the historical client. Every change to the
# input, order, revision or executable is bound by the pre-run freeze.
http.SPEC = dict(http.SPEC, revisions={a:PLAN[a] for a in "AB"}, cells=PLAN["cells"])
original_inputs = http.inputs


def inputs():
    paths = [Path(__file__), PLAN_PATH, HERE / "http-arms.json", OLD / "http.jsonl"]
    return {**original_inputs(), **{str(p.relative_to(ROOT)):http.probe.sha(p) for p in paths}}


http.inputs = inputs


def pin_builds(builds):
    records = {}
    for a in "AB":
        record = json.loads((builds/a/"http-build.json").read_bytes())
        http.require(record["revision"] == PLAN[a], "wrong revision")
        http.verify(PLAN[a],record)
        http.require(record["sha256"] == http.probe.sha(builds/a/"monolith"), "executable digest mismatch")
        records[a] = hashlib.sha256(json.dumps(record,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    prior = json.loads((OLD/"http-freeze.json").read_bytes())["arms"]["A"]
    control = json.loads((builds/"A/http-build.json").read_bytes())
    http.require(control["sha256"] == prior["sha256"] and control["sources"] == prior["sources"],
                 "current baseline must reproduce the #108 shipped binary")
    http.write_new(HERE/"http-arms.json",records)


def configure():
    http.SPEC["build_record_sha256"] = json.loads((HERE/"http-arms.json").read_bytes())


def endpoints(path):
    refs = {}
    for line in path.read_bytes().splitlines():
        r = json.loads(line)
        if r["event"] != "timed":
            continue
        for index, response in enumerate(r["responses"]):
            key = (r["length"],index)
            value = (response["tokens"],response["done"])
            http.require(refs.setdefault(key,value) == value, "inconsistent generated response")
    return refs


def score(out):
    configure()
    result = http.score(out)
    http.require(endpoints(out/"http.jsonl") == endpoints(OLD/"http.jsonl"), "stream outputs differ from #108")
    result["matches_previous_responses"] = True
    result["journal_sha256"] = http.probe.sha(out/"http.jsonl")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action",required=True)
    b = subs.add_parser("build")
    b.add_argument("arm",choices=["A","B"])
    b.add_argument("builds",type=Path)
    subs.add_parser("pin").add_argument("builds",type=Path)
    f = subs.add_parser("freeze")
    f.add_argument("builds",type=Path)
    f.add_argument("out",type=Path)
    r = subs.add_parser("run")
    for key in ("snapshot","builds","out"):
        r.add_argument(key,type=Path)
    subs.add_parser("score").add_argument("out",type=Path)
    args = parser.parse_args()
    if args.action == "build":
        http.build(args.arm, PLAN[args.arm], args.builds.resolve())
    elif args.action == "pin":
        pin_builds(args.builds)
    elif args.action == "freeze":
        configure()
        args.out.mkdir(parents=True,exist_ok=True)
        http.write_new(args.out/"http-freeze.json",http.prepare_freeze(args.builds.resolve()))
    elif args.action == "run":
        configure()
        http.run(args.snapshot.resolve(),args.builds.resolve(),args.out.resolve())
    else:
        print(json.dumps(score(args.out),indent=2))
