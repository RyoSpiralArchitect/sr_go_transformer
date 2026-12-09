# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Measure the first four-head worker group on each layer of the singleton decode."""
import argparse
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-qwen-ffn-20261208"))
import phase

BASE = "7f8c0adaaa4ece48b89fb0291aa6dc6044f06b16"
original_instrument = phase.instrument


def instrument(src):
    path = src / phase.TARGET
    code = path.read_text()
    original_instrument(src)  # Install the existing fixed-KV response fields.
    entry = "func attendSevenKVBlock["
    code = phase.replace(code, entry, "var ffnMeasure bool\nvar ffnTimes [5]int64\n\n" + entry)
    begin = code.index(entry)
    end = code.index("// The key and value passes", begin)
    body = code[begin:end]
    anchor = "\tfor pageIndex, page := range pages {"
    idx = body.index(anchor)
    body = body[:idx] + "\tmeasure := ffnMeasure && head == 0 && len(scores) == 4\n\tvar mark time.Time\n\tif measure { mark = time.Now() }\n" + body[idx:]
    for slot, anchor in enumerate(("\tfor i := 0; i < len(scores); i++ {", "\tclear(out)", "\t\treturn\n")):
        body = phase.replace(body, anchor, f"\tif measure {{ ffnTimes[{slot}] += time.Since(mark).Nanoseconds(); mark = time.Now() }}\n" + anchor)
    code = code[:begin] + body + code[end:]
    anchor = "w.attend(executor, c, l, n, attention)"
    code = phase.replace(code, anchor, "var attStart time.Time\n\t\tif ffnMeasure { attStart = time.Now() }\n\t\t"+anchor+"\n\t\tif ffnMeasure { ffnTimes[3] += time.Since(attStart).Nanoseconds() }")
    path.write_text(code)


def score(out):
    rows = [json.loads(line) for line in (out / "phase.jsonl").read_bytes().splitlines()]
    _, _, _, _, signature, _, _ = next(phase.fixed.cells())
    samples = []
    phase.require(len(rows) == 9, "wrong sample count")
    for i, row in enumerate(rows):
        times = phase.fixed.check_sample(row["reply"], signature)
        parts = row["reply"]["stage_ns"]
        phase.require(row["sample"] == i and len(parts) == 7 and all(
            len(s) == 5 and all(v > 0 for v in s[:4]) and sum(s[:3]) <= s[3] <= ns
            for s, ns in zip(parts, times)), "invalid stage intervals")
        if i:
            samples.append([sum(x) for x in zip(*parts)][:4] + [sum(times)])
    return dict(median_ns=dict(zip(("key", "softmax", "value", "joined_attention", "decode"),
                                   map(median, zip(*samples)))), samples=len(samples),
                journal_sha256=phase.probe.sha(out / "phase.jsonl"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("canonical", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    phase.instrument, phase.score = instrument, score
    phase.__file__ = __file__
    phase.run(args.snapshot.resolve(), args.canonical.resolve(), args.out.resolve(), BASE)
