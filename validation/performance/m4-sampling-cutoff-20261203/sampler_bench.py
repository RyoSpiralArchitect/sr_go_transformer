"""Paired release-binary benchmark of the existing seeded bounded sampler."""
import argparse
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess

SIZES = (258, 32768, 50257, 151936)
ORDERS = ("AB", "BA", "BA", "AB", "BA", "AB", "AB", "BA")
FLAGS = ["-test.run=^$", "-test.bench=^BenchmarkBoundedTopKSampling$/^vocab(258|32768|50257|151936)$/^k40$/^temp0.8$/^reversefalse$/^after$", "-test.benchtime=200x", "-test.cpu=4", "-test.benchmem"]
RESULT = re.compile(r"^BenchmarkBoundedTopKSampling/vocab(\d+)/k40/temp0.8/reversefalse/after-4\s+200\s+([\d.]+) ns/op\s+(\d+) B/op\s+(\d+) allocs/op$", re.M)

def score(rows):
    if [(r["pair"], r["arm"]) for r in rows] != [(i, arm) for i, order in enumerate(ORDERS, 1) for arm in order]:
        raise ValueError("unexpected arm schedule")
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
    manifest = json.loads(Path(__file__).with_name("bench-binaries.json").read_text())
    binaries = {"A": a.resolve(), "B": b.resolve()}
    for key, exe in binaries.items():
        if hashlib.sha256(exe.read_bytes()).hexdigest() != manifest[key]["sha256"]:
            raise ValueError("benchmark executable differs from manifest")
    with output.open("x") as f:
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
    print(json.dumps(score([json.loads(line) for line in args.journal.read_text().splitlines()]), indent=2))
