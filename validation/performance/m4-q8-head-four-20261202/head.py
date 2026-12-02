#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build ordinary decoder arms, run the frozen four blocks and replay the Q8 head decision."""

import argparse
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
RELEASE = HERE.parent / "m4-compact-attention-20261202"
TILES = HERE.parent / "m4-down-four-outputs-20261202"
sys.path.insert(0, str(TILES))
from ordinary import assess_blocks, down, probe, require

SPEC = json.loads((HERE / "protocol.json").read_bytes())


def write_json(path, value):
    with path.open("x") as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + "\n")


def design():
    down.design()
    for key, path in (("ordinary_protocol", down.HERE / "protocol.json"),
                      ("projection_protocol", TILES / "protocol.json"),
                      ("parent_protocol", RELEASE / "protocol.json"),
                      ("parent_builds", RELEASE / "builds.json")):
        require(probe.sha(path) == SPEC[key], "different parent study: " + key)
    require(all(re.fullmatch(r"[0-9a-f]{40}", SPEC[k]) for k in ("release", "candidate")) and
            SPEC["release"] != SPEC["candidate"] and SPEC["executor_bytes"] == 120, "invalid arm design")


def check_arms(manifest):
    reference = json.loads((RELEASE / "builds.json").read_bytes())["B"]
    require(all(manifest["A"][key] == reference[key] for key in ("sources", "binary")),
            "release differs from the adopted #100 binary or source")
    for label, key in (("A", "release"), ("B", "candidate")):
        require(manifest[label]["revision"] == SPEC[key], "wrong ordinary arm revision")
    require(manifest["A"]["binary"] != manifest["B"]["binary"], "identical ordinary arms")


def build(fixture, out, go):
    design()
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == down.SPEC["go"], "wrong native compiler")
    out.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for label, key in (("A", "release"), ("B", "candidate")):
        ref = SPEC[key]
        manifest[label] = dict(revision=ref, **down.compile_files(down.sources(fixture, ref), out / label, go, env))
    check_arms(manifest)
    write_json(out / "builds.json", manifest)


def identities():
    design()
    check_arms(json.loads((HERE / "builds.json").read_bytes()))
    # Import the capture and reference verifiers as well as their inherited collector modules.
    import capture
    import reference
    pinned = [Path(module.__file__).resolve() for module in (capture, reference)]
    pinned += [Path(__file__).resolve(), HERE / "capture.go.txt", HERE / "reference.go.txt"]
    pinned += [Path(sys.modules[module].__file__).resolve() for module in (
        "ordinary", "measure_tiles", "assess_tiles", "experiment", "assess_real", "kernels",
        "down", "trial", "score", "replay", "barrier", "study", "build", "measure", "probe", "run", "variants")]
    return dict(protocol=probe.sha(HERE / "protocol.json"), builds=probe.sha(HERE / "builds.json"),
                build=probe.sha(HERE / "build.json"), reference=probe.sha(HERE / "reference.json"),
                reference_build=probe.sha(HERE / "reference-build.json"),
                routing=probe.sha(HERE / "routing.json"), routing_build=probe.sha(HERE / "routing-build.json"),
                drivers={str(p.relative_to(HERE.parent)): probe.sha(p) for p in pinned})


def screen_result(path):
    from capture import score_screen
    from reference import verify

    pins = identities()
    require(json.loads((HERE / "pins.json").read_bytes()) == pins, "study differs from frozen pins")
    verify()
    screen = score_screen(path)
    require(screen["journal_sha256"] == probe.sha(path), "different screen journal")
    return pins, screen


def run(models, builds, out, screen_path):
    _, screen = screen_result(screen_path)
    require(screen["passed"], "projection screen did not pass")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "collection.jsonl").open("x", buffering=1) as ledger:
        for name, model in down.SPEC["order"]:
            begin = time.monotonic_ns()
            down.run(model, models[model], builds, out / name, False, archive=HERE,
                     candidate_executor_bytes=SPEC["executor_bytes"])
            stamp = dict(block=name, begin=begin, end=time.monotonic_ns(), screen=screen["journal_sha256"],
                         sha256=probe.sha(down.journal_path(out, name)))
            print(json.dumps(stamp), file=ledger)


def decision(directory, screen_path):
    pins, screen = screen_result(screen_path)
    digest = screen["journal_sha256"]
    if not screen["passed"]:
        require(not directory.exists(), "ordinary collection exists after failed projection screen")
        return dict(screen_sha256=digest, screen_passed=False, ordinary=None, adopt=False)
    for stamp in map(json.loads, (directory / "collection.jsonl").read_bytes().splitlines()):
        require(stamp.get("screen") == digest, "ordinary block references a different screen")
    report = assess_blocks(directory, HERE, pins["protocol"], pins["builds"], SPEC["executor_bytes"])
    return dict(screen_sha256=digest, screen_passed=True, ordinary=report, adopt=report["passed"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    sub.add_parser("pin")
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
    elif args.action == "pin":
        write_json(HERE / "pins.json", identities())
    elif args.action == "run":
        run({"llama32-3b": args.llama, "qwen25": args.qwen, "gpt2": args.gpt2},
            args.builds.resolve(), args.out.resolve(), args.screen.resolve())
    else:
        print(json.dumps(decision(args.directory, args.screen), indent=2, allow_nan=False))
