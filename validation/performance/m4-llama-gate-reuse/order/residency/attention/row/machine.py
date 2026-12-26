# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Record code sizes and compare disassembled ARM64 mnemonic streams."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import pair
from order.panel import probe, require


def parse(block):
    head, *body = block.splitlines()
    if "go.shape.[1]" in head and "pendingKVHead" in head:
        return None
    dtype = "FP16" if "go.shape.uint16" in head else "FP32"
    group = re.search(r"go\.shape\.\[([34])\]\[\]float32", head)
    label = "range" if "attentionSharedKVRange[" in head else group[1]
    codes = []
    for line in body:
        if not line.strip():
            continue
        _, _, word, op, *_ = line.split()
        require(len(word) == 8 and (op != "?" or word == "00000000"), "unknown instruction")
        codes.append((word, op))
    return dtype + "_" + label, codes


def inspect(binary, manifest):
    require(probe.sha(binary) == manifest["binary_sha256"], "wrong binary")
    out = subprocess.check_output(
        ["go", "tool", "objdump", "-s", r"\.(attendSharedKV|attentionSharedKVRange)\[", binary], text=True
    )
    records = [parse(s) for s in out.split("TEXT ")[1:]]
    entries = [r for r in records if r]
    expected = {f"{t}_{g}" for t in ("FP16", "FP32") for g in ("3", "4", "range")}
    require(len(entries) == 6 and set(dict(entries)) == expected, "wrong symbol set")
    return dict(entries)


def describe(items):
    ops = [op for word, op in items if word not in ("00000000", "d503201f")]
    return dict(
        symbol_bytes=len(items) * 4,
        zeros=items.count(("00000000", "?")),
        nops=items.count(("d503201f", "NOOP")),
        mnemonics=len(ops),
        mnemonic_sha256=hashlib.sha256(" ".join(ops).encode()).hexdigest(),
    )


def audit(folder):
    builds = pair.manifests("Z")
    require(probe.command("go", "version") == builds["F"]["go"], "toolchain")
    sides = {a: inspect(folder / a, m) for a, m in builds.items()}
    result = {}
    for name in sorted(sides["F"]):
        old, new = (sides[a][name] for a in "FZ")
        a, b = (Counter(op for word, op in v if word not in ("00000000", "d503201f")) for v in (old, new))
        result[name] = dict(
            F=describe(old),
            Z=describe(new),
            same_counts=a == b,
            same_words=[w for w, _ in old] == [w for w, _ in new],
        )
    return dict(
        go=builds["F"]["go"], binaries={a: m["binary_sha256"] for a, m in builds.items()}, symbols=result
    )


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))
