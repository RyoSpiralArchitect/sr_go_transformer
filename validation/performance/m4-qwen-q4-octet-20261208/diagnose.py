#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare Gate/Up tile widths in one instrumented fixed-KV resident."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-qwen-ffn-20261208"))
import phase
import placement

placement.HERE = HERE
placement.OPS = {"O": "four-outputs", "W": "eight-outputs"}
# The shared recorder binds this entry point to the diagnostic journal.
placement.__file__ = __file__
score_decodes = placement.score


def overlay(src):
    phase.instrument(src)
    target = src / phase.TARGET
    s = target.read_text()
    entry = "func (w *decodeWorkspace) projectQwenGateUpRange"
    s = phase.replace(s, entry, "var eightOutputs bool\n\n" + entry)
    guard = "\tif q4QwenGateUpEightDot != nil {"
    target.write_text(phase.replace(s, guard, "\tif eightOutputs && q4QwenGateUpEightDot != nil {"))

    fixture = src / "cmd/monolith/fixed_resident_test.go"
    anchor = 'case "isolated","post","control-tile":'
    s = phase.replace(fixture.read_text(), anchor, '''case "four-outputs","eight-outputs":
            eightOutputs = req.Op == "eight-outputs"
            reply(state.sample(t,&r,"isolated"))
        ''' + anchor)
    fixture.write_text(s)
    return {name: phase.probe.sha(src / name) for name in
            (phase.TARGET, phase.FIXTURE, str(fixture.relative_to(src)))}


def score(out):
    decodes = score_decodes(out)
    rows = [json.loads(line) for line in (out / "placement.jsonl").read_bytes().splitlines()]
    samples = {"OW": [], "WO": [], "OO": [], "WW": []}
    for a, b in zip(rows[::2], rows[1::2]):
        times = []
        for row in (a, b):
            steps = row["reply"]["decode_ns"]
            parts = row["reply"]["stage_ns"]
            phase.require(len(parts) == 7 and all(
                len(s) == len(phase.STAGES) and all(type(n) is int and n > 0 for n in s)
                and sum(s) <= elapsed for s, elapsed in zip(parts, steps)
            ), "invalid stage intervals")
            times.append(sum(s[0] for s in parts))
        if a["pair"]:
            order = a["arm"] + b["arm"]
            samples[order].append(Fraction(times[0], times[1]) if order == "WO" else Fraction(times[1], times[0]))
    ratios = samples["OW"] + samples["WO"]
    return dict(decodes, gate_up=dict(median_ratio=str(median(ratios)), wins=sum(r < 1 for r in ratios),
                by_order={k: str(median(v)) for k,v in samples.items()},
                ratios={k: [str(x) for x in v] for k,v in samples.items()}))


placement.overlay = overlay
placement.score = score

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    run = modes.add_parser("run")
    for name in ("snapshot", "canonical", "out"):
        run.add_argument(name, type=Path)
    modes.add_parser("score").add_argument("out", type=Path)
    args = cli.parse_args()
    if args.action == "run":
        placement.collect(args.snapshot.resolve(), args.canonical.resolve(), args.out.resolve())
    else:
        print(json.dumps(score(args.out.resolve()), indent=2))
