#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and run the repaired ordinary fixture; preserve the original stage and failed attempt."""
import argparse
from pathlib import Path

import tile

original_fixture = tile.fixture
original_inputs = tile.inputs
OLD = """branch := trialResident{m: r.m, e: r.e, caches: caches, first: logits, work: r.work}
		reply["decode"] = branch.decode(t)
		r.work = branch.work"""
NEW = """parentCaches, parentFirst := r.caches, r.first
		defer func() { r.caches, r.first = parentCaches, parentFirst }()
		r.caches, r.first = caches, logits
		reply["decode"] = r.decode(t)"""


def fixture(package, mode):
    original_fixture(package, mode)
    if mode == "ordinary":
        path = package / "tile_test.go"
        text = path.read_text()
        tile.require(text.count(OLD) == 1, "unexpected ordinary fixture")
        # The Go executor caches closures over the resident workspace's address.
        # Keep that address for its entire lifetime; swap only caches and logits.
        path.write_text(text.replace(OLD, NEW))


def inputs():
    return {**original_inputs(), str(Path(__file__).resolve().relative_to(tile.ROOT)): tile.probe.sha(Path(__file__))}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("revision")
    b.add_argument("arm", choices=("A", "B"))
    b.add_argument("builds", type=Path)
    r = sub.add_parser("run")
    r.add_argument("snapshot", type=Path)
    r.add_argument("builds", type=Path)
    r.add_argument("out", type=Path)
    args = p.parse_args()
    tile.fixture, tile.inputs = fixture, inputs
    if args.action == "build":
        tile.build(args.revision, args.arm, args.builds.resolve(), "go")
    else:
        tile.collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve(), "pairs")


if __name__ == "__main__":
    main()
