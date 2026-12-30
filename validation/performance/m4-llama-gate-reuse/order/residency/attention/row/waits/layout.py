# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Distinguish a source-level bypass from identical machine code."""

from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row import machine
from order.residency.attention.row.waits import direct, private
from order.panel import probe, require

SYMBOLS = (
    "(*Model).prefillSelected",
    "(*kernelExecutor).run",
    "(*kernelExecutor).parallel",
    "(*kernelExecutor).parallelDenseOrFourOutput",
    "(*kernelExecutor).parallelDenseOrFourOutput.func1",
    "(*decodeWorkspace).projectAndAttendRow",
    "(*decodeWorkspace).projectAndAttendRowRange",
    "(*decodeWorkspace).projectGroupedGateUpRange",
    "linearQ4Into",
    "linearQ4Into.func2",
    "linearQ4Range",
    "linearQ4OutputQuadDirectRange",
)


def inspect(folder, arm, build):
    binary = folder / arm
    require(
        probe.sha(binary) == build["binary_sha256"] and probe.command("go", "version") == build["go"],
        "wrong binary",
    )
    pattern = r"\.(" + "|".join(re.escape(s) for s in SYMBOLS) + ")$"
    text = subprocess.check_output(["go", "tool", "objdump", "-s", pattern, binary], text=True)
    records = {}
    for chunk in text.split("TEXT ")[1:]:
        head, *lines = chunk.splitlines()
        name = head.split("(SB)")[0].split("/monolith.")[-1]
        require(name in SYMBOLS and name not in records, "unexpected symbol")
        records[name] = []
        for line in lines:
            if line.strip():
                _, _, word, op, *_ = line.split()
                require(len(word) == 8 and (op != "?" or word == "00000000"), "decoder")
                records[name].append((word, op))
    require(records.keys() == set(SYMBOLS), "missing symbol")
    return records


def audit(folder, candidate="P"):
    builds = private.manifests(folder, "ZN") if candidate == "N" else direct.manifest(folder, candidate)
    sides = {a: inspect(folder, a, v) for a, v in builds.items()}
    result = {}
    for name in SYMBOLS:
        left, right = (sides[a][name] for a in ("Z", candidate))
        x, y = (Counter(op for word, op in v if word not in ("00000000", "d503201f")) for v in (left, right))
        result[name] = dict(
            Z=machine.describe(left),
            **{candidate: machine.describe(right)},
            same_words=left == right,
            removed=dict(x - y),
            added=dict(y - x),
        )
    return dict(binaries={a: v["binary_sha256"] for a, v in builds.items()}, symbols=result)


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1]), *sys.argv[2:]), indent=2))
