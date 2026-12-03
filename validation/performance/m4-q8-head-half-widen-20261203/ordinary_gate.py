#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Run the released A and qualified D in the ordinary one- and two-session decoder."""
import argparse
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-single-20261202"
sys.path.insert(0, str(PRIOR))
import head
import screen

down, probe, require = head.down, head.probe, head.require


def check_builds(manifest):
    revisions = head.read(HERE / "protocol.json")["revisions"]
    original = head.read(PRIOR / "builds.json")
    require(set(revisions) == {"A", "C", "D"} and len(set(revisions.values())) == 3 and
            all(re.fullmatch("[0-9a-f]{40}", ref) for ref in revisions.values()), "invalid arm revisions")
    require(set(manifest) == {"A", "B"} and manifest["A"]["revision"] == revisions["A"] and
            manifest["B"]["revision"] == revisions["D"], "ordinary B must be candidate D")
    release, candidate = manifest["A"], manifest["B"]
    require(all(release[key] == original["A"][key] for key in ("binary", "sources")),
            "baseline no longer reproduces the released executable")
    require(re.fullmatch("[0-9a-f]{64}", candidate["binary"]) and
            candidate["binary"] not in {b["binary"] for b in original.values()},
            "candidate must be a distinct ordinary executable")
    a, b = release["sources"], candidate["sources"]
    require(a.keys() == b.keys() and {name for name in a if a[name] != b[name]} ==
            {"cmd/monolith/q8_head_darwin_arm64.go", "cmd/monolith/q8_head_darwin_arm64.s"},
            "candidate changed the fixture or a different production source")


def build(fixture, out, go):
    require(head.identities() == head.read(PRIOR / "pins.json"), "inherited gate or build fixture changed")
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == down.SPEC["go"], "unexpected compiler")
    refs = head.read(HERE / "protocol.json")["revisions"]
    out.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for label, arm in (("A", "A"), ("B", "D")):
        ref = refs[arm]
        binary = down.compile_files(down.sources(fixture, ref), out / label, go, env)
        manifest[label] = dict(revision=ref, **binary)
    check_builds(manifest)
    head.write_json(out / "builds.json", manifest)


def qualified(path):
    require(head.identities() == head.read(PRIOR / "pins.json"), "inherited ordinary scorer changed")
    check_builds(head.read(HERE / "builds.json"))
    result = screen.score(path)
    require(result["journal_sha256"] == probe.sha(path) and
            result["selected"] == ("D" if result["passed"] else "A"), "inconsistent screen result")
    return result


def run(models, builds, out, path):
    result = qualified(path)
    require(result["passed"], "candidate did not qualify for ordinary timing")
    require(head.read(builds / "builds.json") == head.read(HERE / "builds.json"),
            "supplied builds differ from the frozen manifests")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "collection.jsonl").open("x", buffering=1) as ledger:
        for name, model in down.SPEC["order"]:
            begin = time.monotonic_ns()
            down.run(model, models[model], builds, out / name, False, archive=HERE,
                     candidate_executor_bytes=head.SPEC["executor_bytes"])
            stamp = dict(block=name, begin=begin, end=time.monotonic_ns(), selected="B",
                         screen=result["journal_sha256"], sha256=probe.sha(down.journal_path(out, name)))
            print(json.dumps(stamp), file=ledger)


def decision(directory, path):
    result = qualified(path)
    report = None
    if result["passed"]:
        # The inherited scorer's paired B is D, bound to its revision and binary in builds.json.
        report = head.ordinary(directory, dict(result, selected="B"), HERE)
    else:
        require(not directory.exists(), "ordinary collection exists after a failed screen")
    adopt = report is not None and report["passed"]
    return dict(screen_sha256=result["journal_sha256"], selected=result["selected"],
                screen_passed=result["passed"], ordinary=report, adopt=adopt, shipped="D" if adopt else "A")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    for key in ("fixture", "out"):
        b.add_argument(key, type=Path)
    b.add_argument("--go", default="go")
    r = sub.add_parser("run")
    for key in ("llama", "qwen", "gpt2", "builds", "out"):
        r.add_argument(key, type=Path)
    r.add_argument("--screen", type=Path, required=True)
    s = sub.add_parser("decision")
    s.add_argument("directory", type=Path)
    s.add_argument("--screen", type=Path, required=True)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        run({"llama32-3b": args.llama, "qwen25": args.qwen, "gpt2": args.gpt2},
            args.builds.resolve(), args.out.resolve(), args.screen.resolve())
    else:
        print(json.dumps(decision(args.directory.resolve(), args.screen.resolve()), indent=2, allow_nan=False))
