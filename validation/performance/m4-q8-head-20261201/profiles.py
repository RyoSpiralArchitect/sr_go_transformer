#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Publish Llama pprof samples with portable mappings and verify their stacks."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

from replay import HERE, assess, sha


def export(run, builds, dest, go):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    digests = assess(run / "events.jsonl", "llama32-3b")["profile_sha256"]
    dest.mkdir(parents=True, exist_ok=False)
    profiles = {}
    for key, expected in digests.items():
        arm = key[0]
        binary = builds / arm / "resident.test"
        original, public = run / f"{key}.pprof", dest / f"{key}.pb.gz"
        if sha(binary) != manifest["builds"][arm]["sha256"] or sha(original) != expected:
            raise ValueError("executable or original profile differs")

        def pprof(*options):
            return subprocess.check_output([go, "tool", "pprof", *options], cwd=binary.parent)

        pprof("-proto", "-output", public, binary.name, original)
        if pprof("-raw", binary.name, original) != pprof("-raw", binary.name, public):
            raise ValueError("archived stacks or samples differ")
        report = pprof(
            "-top", "-flat", "-unit=ms", "-nodefraction=0", "-nodecount=0", binary.name, public
        ).decode()
        total = int(re.search(r"Total samples = (\d+)ms", report)[1])
        flat = Counter()
        for line in report.splitlines():
            parts = line.split(maxsplit=5)
            if len(parts) == 6 and re.fullmatch(r"\d+ms", parts[0]):
                flat[parts[5].removesuffix(" (inline)")] += int(parts[0][:-2])
        if total <= 0 or sum(flat.values()) != total:
            raise ValueError("incomplete flat CPU counts")
        head = sum(
            ms
            for symbol, ms in flat.items()
            if re.search(r"\.(linearQ8Into|dotQ8PairBlock64|linearQ8HeadNEON|dotQ8HeadNEON)(\.|$)", symbol)
        )
        native = any("dotQ8HeadNEON" in fn and ms > 0 for fn, ms in flat.items())
        if not head or native != (arm == "B"):
            raise ValueError("Q8 profile does not match the expected implementation")
        profiles[key] = dict(
            original_sha256=expected,
            published_sha256=sha(public),
            total_cpu_ms=total,
            head_flat_cpu_ms=head,
            flat_cpu_ms=dict(flat.most_common()),
        )
    (dest / "summary.json").write_text(json.dumps(profiles, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "builds", "dest"):
        cli.add_argument(name, type=lambda s: Path(s).resolve())
    cli.add_argument("--go", default="go")
    args = cli.parse_args()
    export(args.run, args.builds, args.dest, args.go)
