#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and compare M4 attention projections in the ordinary resident decoder."""

import argparse
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
RELEASE = HERE.parent / "m4-compact-down-four-20261202"
sys.path.insert(0, str(HERE.parent / "m4-down-four-outputs-20261202"))
from ordinary import assess_blocks, down, probe, require

SPEC = json.loads((HERE / "protocol.json").read_bytes())


def write_json(path, value):
    with path.open("x") as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + "\n")


def check_design():
    down.design()
    require(probe.sha(down.HERE / "protocol.json") == SPEC["ordinary_protocol"] and
            probe.sha(RELEASE / "protocol.json") == SPEC["parent_protocol"] and
            probe.sha(RELEASE / "builds.json") == SPEC["parent_builds"], "wrong parent study")
    require(all(re.fullmatch(r"[a-f0-9]{40}", SPEC[k]) for k in ("release", "candidate")) and
            SPEC["release"] != SPEC["candidate"] and SPEC["executor_bytes"] == 120, "invalid arm design")


def check_arms(manifest):
    baseline = json.loads((RELEASE / "builds.json").read_bytes())["B"]
    require(all(manifest["A"][k] == baseline[k] for k in ("sources", "binary")),
            "baseline differs from the adopted #99 binary or source")
    for arm, key in (("A", "release"), ("B", "candidate")):
        require(manifest[arm]["revision"] == SPEC[key], "incorrect arm revision")
    require(manifest["A"]["binary"] != manifest["B"]["binary"], "candidate and baseline binaries are identical")


def build(fixture, out, go):
    check_design()
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == down.SPEC["go"], "wrong Go compiler")
    out.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for arm, key in (("A", "release"), ("B", "candidate")):
        rev = SPEC[key]
        manifest[arm] = dict(revision=rev, **down.compile_files(down.sources(fixture, rev), out / arm, go, env))
    check_arms(manifest)
    write_json(out / "builds.json", manifest)


def identities():
    check_design()
    check_arms(json.loads((HERE / "builds.json").read_bytes()))
    # Include the acquisition/scoring modules actually used in the ordinary decoder run.
    paths = [Path(__file__).resolve(), HERE / "attention_witness.py", HERE / "attention_witness.go.txt",
             RELEASE / "ffn_witness.py"] + [
        Path(sys.modules[name].__file__).resolve() for name in
        ("ordinary", "measure_tiles", "assess_tiles", "experiment", "assess_real", "kernels",
         "down", "trial", "score", "replay", "barrier", "study", "build", "measure", "probe", "run", "variants")
    ]
    return dict(protocol=probe.sha(HERE / "protocol.json"), builds=probe.sha(HERE / "builds.json"),
                witness_builds=probe.sha(HERE / "witness-builds.json"),
                drivers={str(p.relative_to(HERE.parent)): probe.sha(p) for p in paths})


def qualified_witness(path):
    from attention_witness import verify

    pins = identities()
    require(json.loads((HERE / "pins.json").read_bytes()) == pins, "study files differ from frozen pins")
    result = verify(path)
    require(result["passed"] and result["journal_sha256"] == probe.sha(path), "invalid attention witness")
    return pins, result["journal_sha256"]


def run(models, builds, out, witness):
    _, signature = qualified_witness(witness)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "collection.jsonl").open("x", buffering=1) as ledger:
        for name, model in down.SPEC["order"]:
            begin = time.monotonic_ns()
            down.run(model, models[model], builds, out / name, False, archive=HERE,
                     candidate_executor_bytes=SPEC["executor_bytes"])
            stamp = dict(block=name, begin=begin, end=time.monotonic_ns(), witness=signature,
                         sha256=probe.sha(down.journal_path(out, name)))
            print(json.dumps(stamp), file=ledger)


def score(directory, witness):
    pins, signature = qualified_witness(witness)
    for row in map(json.loads, (directory / "collection.jsonl").read_bytes().splitlines()):
        require(row.get("witness") == signature, "collection references another attention witness")
    report = assess_blocks(directory, HERE, pins["protocol"], pins["builds"], SPEC["executor_bytes"])
    return dict(report, witness_sha256=signature, adopt=report["passed"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    sub.add_parser("pin", help="freeze the protocol, compiled manifests and collector hashes before acquisition")
    r = sub.add_parser("run")
    for key in ("llama", "qwen", "gpt2", "builds", "out"):
        r.add_argument(key, type=Path)
    r.add_argument("--witness", type=Path, required=True)
    s = sub.add_parser("score")
    s.add_argument("directory", type=Path)
    s.add_argument("--witness", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "pin":
        write_json(HERE / "pins.json", identities())
    elif args.action == "run":
        run({"llama32-3b": args.llama, "qwen25": args.qwen, "gpt2": args.gpt2},
            args.builds.resolve(), args.out.resolve(), args.witness.resolve())
    else:
        print(json.dumps(score(args.directory, args.witness), indent=2, allow_nan=False))
