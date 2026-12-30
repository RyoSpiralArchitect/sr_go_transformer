# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Descriptive decomposition after the paired comparison. No selection."""

from collections import defaultdict
from itertools import groupby
import json
from pathlib import Path
from statistics import mean
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import archive, direct, report
from order.panel import require


def partition(row, index):
    sample = row["sample"]
    wall = sample["ns"][index]
    cpu = sum(sample["CPU"][index])
    out = dict(wall=wall, cpu=cpu)
    if "path" in row:
        phases = row["path"][index]
        totals = dict(zip(archive.COLUMNS, map(sum, zip(*phases.values()))))
        parts = {k: totals[k] for k in archive.PATH}
        parts["outside"] = wall - totals["span"]
        require(sum(parts.values()) == wall and min(parts.values()) >= 0, "dispatch interval")
        out.update(parts)
    if "events" in row:
        frame = row["events"][index]
        out.update(report.owner_parts(wall, frame))
        # Worker time is descriptive, never part of the owner decomposition.
        out["all_wakes"] = sum(event[1] for event in frame["wake"])
        out["after_preemption"] = sum(t for worker, t in frame["preempt"] if worker < 4)
    return out


def describe(steps):
    require(len(steps) > 0 and len(steps) % 4 == 0, "uneven quarters")
    ordered = sorted(steps, key=lambda s: s["wall"])
    n = len(steps) // 4

    def average(block):
        values = {k: mean(s[k] for s in block) for k in steps[0]}
        return dict(means_ns=values, cpu_per_wall=values["cpu"] / values["wall"])

    return dict(count=n, fast=average(ordered[:n]), slow=average(ordered[-n:]), all=average(ordered))


def mixed(key):
    if key == "confirm":
        rows = direct.read(HERE / key, "S")[0]["dual"]
        for (_, index), group in groupby(rows, lambda r: (r["batch"], r["pair"])):
            pair = list(group)
            require(len(pair) == 2, "pair size")
            if index and pair[0]["arm"] != pair[1]["arm"]:
                yield from pair
    else:
        for r in report.read(key)[1]:
            if r["cell"] == "dual" and r["kind"] == "mixed":
                yield r


def score():
    data = {}
    for key in ("K", "X", "Y", "confirm"):
        steps = defaultdict(list)
        for row in mixed(key):
            steps[row["arm"]].extend(partition(row, i) for i in range(7))
        data[key] = {a: describe(v) for a, v in steps.items()}
    return data


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
