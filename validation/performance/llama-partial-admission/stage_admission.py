# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Generate admission cases and instrument only private test builds."""

import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "llama-paired-streams"))
import stage_paired as stage

BASE = "3252e0a662ceb61ed0c8ac544d61f4c4a7d543b8"
RUNTIME = "e0b473b206be6dbddb169224581a8d3711d02aea"
GROUPS = {"eight": "AH", "fifteen": "AJ", "bos": "AC", "matching": "AB", "single": "A"}


def schedule(first, rounds):
    keys = list(GROUPS)
    for i in range(rounds):
        order = keys[i % 5:] + keys[:i % 5]
        for group in order:
            j = keys.index(group)
            cohort = GROUPS[group]
            if (i + j) % 2:
                cohort = cohort[::-1]
            for arm in (first, first[::-1], first[::-1], first)[(i + j) % 4]:
                yield arm, group, i, cohort


def scenarios(mode):
    def entry(arm, group, i, order, length=64):
        return dict(Group=group, Round=i, Arm=arm, Order=order, Length=length,
                    Delay=int(len(order) > 1), Chunk=16 if length == 64 else 64, Limit=8)

    if mode in ("D", "P"):
        return [entry(mode, "bits", i, order, 1024 if order == "AK" else 64)
                for i, order in enumerate(("AB", "BA", "AC", "CA", "AH", "HA", "AJ", "JA", "AK"))]
    if mode != "actor":
        raise ValueError(mode)
    return [entry(arm, "warm", -1, "AH") for arm in "DP"] + [
        entry(*row) for row in schedule("DP", 16)]


def prepare(folder, mode):
    plan = scenarios(mode)
    original = stage.RUNTIME
    try:
        stage.RUNTIME = BASE if mode == "D" else RUNTIME
        stage.prepare(folder, "actor" if mode == "actor" else "bits")
    finally:
        stage.RUNTIME = original
    (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    package = folder / "src/cmd/monolith"

    def change(name, *pairs):
        file = package / name
        code = file.read_text()
        for old, new in pairs:
            code = stage.stage.replace(code, old, new)
        file.write_text(code)

    if mode == "D":
        change("study_switch_test.go", ('p.Arm != "P"', 'p.Arm != "D"'))
    if mode == "actor":
        change("study_switch_test.go", ('c.CoalescePrefill = p.Arm == "P"', 'c.CoalescePrefill = true'))
        change("monolith.go",
               ("type Engine struct {", "type Engine struct {\n studyPartial bool"),
               ("if end < pos && len(b) < len(a) {",
                "if end < pos && (!e.studyPartial || len(b) < len(a)) {"))
        change("concurrent_study_test.go",
               ("e.studyDelay = p.Delay", 'e.studyDelay = p.Delay\n e.studyPartial = p.Arm == "P"'))
    subprocess.run(["gofmt", "-w", "monolith.go", "concurrent_study_test.go", "study_switch_test.go"],
                   cwd=package, check=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), sys.argv[2])
