# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Paired release-binary benchmark of the existing seeded bounded sampler."""
import argparse
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess

SIZES = (258, 32768, 50257, 151936)
ORDERS = ("AB", "BA", "BA", "AB", "BA", "AB", "AB", "BA")
FLAGS = ["-test.run=^$", "-test.bench=^BenchmarkBoundedTopKSampling$/^vocab(258|32768|50257|151936)$/^k40$/^temp0.8$/^reversefalse$/^after$", "-test.benchtime=200x", "-test.cpu=4", "-test.benchmem"]
RESULT = re.compile(r"^BenchmarkBoundedTopKSampling/vocab(\d+)/k40/temp0.8/reversefalse/after-4\s+200\s+([\d.]+) ns/op\s+(\d+) B/op\s+(\d+) allocs/op$", re.M)
MANIFEST = Path(__file__).with_name("bench-binaries.json")
# Pinned before collection at e9733b1. The original journal had no header.
MANIFEST_SHA256 = "070e13d84e08ba951e82fed50bb9c65786e104e9c0a52bbca5bf9c3b631dcf1a"
ORIGINAL_JOURNAL = "6df561e9ee9547f7c2b856b0b7dfbd9ac9c30eac3fb15ea96ab0c58da9f4093b"
HOST = {"system": "Darwin", "arch": "arm64", "cpu": "Apple M4"}

def expected_header():
    raw = MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("changed benchmark binary manifest")
    return dict(event="start", host=HOST, binaries=json.loads(raw),
                collector_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())

def collect_header(binaries):
    header = expected_header()
    if (platform.system(), platform.machine()) != (HOST["system"], HOST["arch"]):
        raise ValueError("benchmark requires Darwin arm64")
    cpu = subprocess.check_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
    if cpu != HOST["cpu"]:
        raise ValueError("benchmark requires an Apple M4")
    for arm, exe in binaries.items():
        if hashlib.sha256(exe.read_bytes()).hexdigest() != header["binaries"][arm]["sha256"]:
            raise ValueError("benchmark executable differs from manifest")
    return header

def score(raw):
    header = expected_header()
    rows = [json.loads(line) for line in raw.splitlines()]
    if hashlib.sha256(raw).hexdigest() != ORIGINAL_JOURNAL:
        if not rows or rows[0] != header:
            raise ValueError("unexpected benchmark journal header")
        rows = rows[1:]
    if [(r["pair"], r["arm"]) for r in rows] != [(i, arm) for i, order in enumerate(ORDERS, 1) for arm in order]:
        raise ValueError("unexpected arm schedule")
    for row in rows:
        if set(row["metrics"]) != {str(n) for n in SIZES}:
            raise ValueError("unexpected benchmark shapes")
        for ns, storage, allocations in row["metrics"].values():
            if (not isinstance(ns, str) or Fraction(ns) <= 0 or
                    any(type(n) is not int or n < 0 for n in (storage, allocations))):
                raise ValueError("invalid benchmark measurement")
    result = {}
    for size in SIZES:
        ratios, objects, storage = [], [], []
        for i in range(0, len(rows), 2):
            pair = {r["arm"]: r["metrics"][str(size)] for r in rows[i:i+2]}
            a, b = pair["A"], pair["B"]
            ratios.append(Fraction(b[0]) / Fraction(a[0]))
            storage.append(b[1] - a[1])
            objects.append(b[2] - a[2])
        median = statistics.median(ratios)
        faster = sum(r < 1 for r in ratios)
        timing = (median <= Fraction(105,100) if size == 258 else median <= Fraction(9,10) and faster >= 7)
        # The runtime randomizes hash layouts. Integer medians allow for a one-byte rounding difference.
        passed = timing and statistics.median(storage) <= 1 and statistics.median(objects) <= 0
        result[str(size)] = dict(ns_ratio=float(median), faster=faster, median_bytes_delta=statistics.median(storage), median_allocs_delta=statistics.median(objects), passed=passed)
    return dict(shapes=result, passed=all(r["passed"] for r in result.values()))

def run(a, b, output):
    binaries = {"A": a.resolve(), "B": b.resolve()}
    header = collect_header(binaries)
    with output.open("x") as f:
        print(json.dumps(header), file=f, flush=True)
        for i, order in enumerate(ORDERS, 1):
            for arm in order:
                p = subprocess.run([str(binaries[arm]), *FLAGS], capture_output=True, text=True, check=True, env={**os.environ, "GOMAXPROCS": "4"})
                values = {n: [t, int(used), int(alloc)] for n, t, used, alloc in RESULT.findall(p.stdout)}
                if set(values) != {str(n) for n in SIZES}:
                    raise ValueError(p.stdout)
                print(json.dumps(dict(pair=i, arm=arm, metrics=values)), file=f, flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    exe = sub.add_parser("run")
    for name in ("a", "b", "journal"):
        exe.add_argument(name, type=Path)
    sub.add_parser("score").add_argument("journal", type=Path)
    args = parser.parse_args()
    if args.cmd == "run":
        run(args.a, args.b, args.journal)
    print(json.dumps(score(args.journal.read_bytes()), indent=2))
