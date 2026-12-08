#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Apply the previous exact fixed-KV and HTTP gates to the eight-output Q4 candidate."""
import argparse
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-qwen-q8-single-20261208"
PINS = json.loads((HERE / "candidate.json").read_bytes())


def driver(kind):
    name = "fixed" if kind == "fixed" else "stream"
    spec = importlib.util.spec_from_file_location("prior_" + name, PREVIOUS / f"{name}.py")
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    old.HERE = HERE
    if kind == "fixed":
        old.BASELINE = PINS["baseline"]
        previous_header = old.header

        def header(out):
            fields = previous_header(out)
            fields["inputs"][str(Path(__file__).relative_to(old.original.ROOT))] = old.probe.sha(Path(__file__))
            return fields

        old.header = header
    else:
        old.REVISIONS = {"A": PINS["baseline"], "B": PINS["candidate"]}
        old.BUILDS = HERE / "http-builds.json"
        previous_inputs = old.ORIGINAL_INPUTS

        def inputs():
            return {**previous_inputs(),
                    str(Path(__file__).relative_to(old.http.ROOT)): old.probe.sha(Path(__file__))}

        old.ORIGINAL_INPUTS = inputs
    return old


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kind", choices=("fixed", "http"))
    actions = cli.add_subparsers(dest="action", required=True)
    commands = [actions.add_parser(name) for name in ("build", "run", "score")]
    commands[0].add_argument("builds", type=Path)
    for key in ("snapshot", "builds", "out"):
        commands[1].add_argument(key, type=Path)
    commands[2].add_argument("out", type=Path)
    args = cli.parse_args()
    old = driver(args.kind)
    if args.action == "build":
        if args.kind == "fixed":
            for arm in "AB":
                old.build(arm, args.builds.resolve())
        else:
            old.build(args.builds.resolve())
    elif args.action == "run":
        inputs = tuple(getattr(args, key).resolve() for key in ("snapshot", "builds", "out"))
        if args.kind == "fixed":
            old.run(*inputs)
        else:
            old.configure()
            old.stream8.collect("controls", *inputs)
    else:
        print(json.dumps(old.score(args.out.resolve()), indent=2))
