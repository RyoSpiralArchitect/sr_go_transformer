#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reuse the exact fixed-KV and HTTP comparisons for the NEON key scores."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-qwen-q4-octet-20261208"))
import compare as prior


def driver(kind):
    prior.HERE = HERE
    prior.PINS = json.loads((HERE / "candidate.json").read_bytes())
    old = prior.driver(kind)
    root = old.original.ROOT if kind == "fixed" else old.http.ROOT
    entries = {
        str(path.relative_to(root)): old.probe.sha(path)
        for path in (Path(__file__), HERE / "protocol.md")
    }

    if kind == "fixed":
        header = old.header

        def with_protocol(out):
            record = header(out)
            record["inputs"].update(entries)
            return record

        old.header = with_protocol
    else:
        original_inputs = old.ORIGINAL_INPUTS
        old.ORIGINAL_INPUTS = lambda: {**original_inputs(), **entries}
    return old


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kind", choices=("fixed", "http"))
    actions = cli.add_subparsers(dest="action", required=True)
    build, run, score = [actions.add_parser(action) for action in ("build", "run", "score")]
    build.add_argument("builds", type=Path)
    for name in ("snapshot", "builds", "out"):
        run.add_argument(name, type=Path)
    score.add_argument("out", type=Path)
    args = cli.parse_args()
    old = driver(args.kind)
    if args.action == "build":
        if args.kind == "fixed":
            for arm in "AB":
                old.build(arm, args.builds.resolve())
        else:
            old.build(args.builds.resolve())
    elif args.action == "run":
        inputs = tuple(getattr(args, name).resolve() for name in ("snapshot", "builds", "out"))
        if args.kind == "fixed":
            old.run(*inputs)
        else:
            old.configure()
            old.stream8.collect("controls", *inputs)
    else:
        print(json.dumps(old.score(args.out.resolve()), indent=2))
