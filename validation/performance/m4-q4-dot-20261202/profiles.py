#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Export portable Llama CPU profiles and count the two targeted scalar/native dots."""

import argparse
import gzip
import json
from pathlib import Path
import re
import subprocess

from assess import assess
from study import HERE, probe


def export(run, builds, dest, go):
    inputs = assess("llama32-3b", run / "events.jsonl")["profile_sha256"]
    manifest = json.loads((HERE / "builds.json").read_bytes())
    dest.mkdir(parents=True, exist_ok=False)
    report = {}
    for key, expected in inputs.items():
        arm, n = key.split("-")
        binary = builds / arm / "resident.test"
        original, public = run / (key + ".pprof"), dest / (key + ".pb.gz")
        if probe.sha(binary) != manifest[arm]["sha256"] or probe.sha(original) != expected:
            raise ValueError("profile or binary differs from the measured run")

        def pprof(*args):
            return subprocess.check_output([go, "tool", "pprof", *args], cwd=binary.parent)

        pprof("-proto", "-output", public, binary.name, original)
        if pprof("-raw", binary.name, public) != pprof("-raw", binary.name, original):
            raise ValueError("portable profile lost samples or stacks")
        if b"/Users/" in gzip.decompress(public.read_bytes()):
            raise ValueError("local path in portable mapping")
        top = pprof(
            "-top", "-flat", "-unit=ms", "-nodefraction=0", "-nodecount=0", binary.name, public
        ).decode()
        total = int(re.search(r"Total samples = (\d+)ms", top)[1])
        flat = {}
        for line in top.splitlines():
            parts = line.split(maxsplit=5)
            if len(parts) == 6 and re.fullmatch(r"\d+ms", parts[0]):
                fn = parts[5].removesuffix(" (inline)")
                flat[fn] = flat.get(fn, 0) + int(parts[0][:-2])
        scalar, native = (
            ("dotQ4OutputQuadDirect64", "dotQ4FFNQuadNEON")
            if n == "1"
            else ("dotQ4TwoRowOutputPair64", "dotQ4FFNPairNEON")
        )

        def count(leaf):
            return sum(ms for fn, ms in flat.items() if leaf in fn)

        if total <= 0 or sum(flat.values()) != total or count(scalar if arm == "A" else native) <= 0:
            raise ValueError("incomplete CPU sample attribution")
        report[key] = dict(
            original_sha256=expected,
            published_sha256=probe.sha(public),
            total_cpu_ms=total,
            scalar_dot_cpu_ms=count(scalar),
            native_dot_cpu_ms=count(native),
            flat_cpu_ms=flat,
        )
    (dest / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "builds", "out"):
        cli.add_argument(name, type=lambda s: Path(s).resolve())
    cli.add_argument("--go", default="go")
    args = cli.parse_args()
    export(args.run, args.builds, args.out, args.go)
