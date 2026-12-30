# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""Describe start skew and influence across all pairs after HTTP collection."""

from itertools import groupby
import gzip
import json
from operator import truediv
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import service
from order.panel import load, require


def influence(pairs, *, ratio=truediv):
    """Report the full symmetric range, without selecting a deletion."""
    require(len(pairs) > 2 and all(z > 0 and s > 0 for z, s in pairs), "missing duration")

    def calc(block):
        return dict(
            median=float(median(ratio(s, z) for z, s in block)),
            total=sum(s for z, s in block) / sum(z for z, s in block),
        )

    full = calc(pairs)
    omitted = [calc(pairs[:i] + pairs[i + 1 :]) for i in range(len(pairs))]
    return dict(
        pairs=len(pairs),
        all=full,
        leave_one_out={k: [min(v[k] for v in omitted), max(v[k] for v in omitted)] for k in full},
    )


def score(root=HERE / "sustained"):
    primary = service.score(root)
    require(primary == load(root, "result.json"), "HTTP scores differ")
    with gzip.open(root / "journal.jsonl.gz", "rt") as f:
        rows = [r for r in map(json.loads, f) if r["event"] == "pulse"]
    shortfalls = []
    paired = ticks = 0
    by_arm = {}
    for arm in "ZS":
        first, last = [], []
        for r in rows:
            if r["cell"] != "dual" or r["arm"] != arm:
                continue
            u = r["result"]
            t1, t2 = [s["times"] for s in u["streams"]]
            n = u["delta"]["ticks"]
            both = len(t1) + len(t2) - n
            paired += both
            ticks += n
            if both != min(len(t1), len(t2)):
                shortfalls.append(
                    dict(
                        batch=r["batch"],
                        pair=r["pair"],
                        kind=r["kind"],
                        arm=arm,
                        order=r["order"],
                        ticks=n,
                        paired=both,
                        first_ns=[t1[0], t2[0]],
                        last_ns=[t1[-1], t2[-1]],
                    )
                )
            if r["kind"] == "mixed":
                first.append(abs(t1[0] - t2[0]))
                last.append(abs(t1[-1] - t2[-1]))
        by_arm[arm] = dict(
            first_ns=median(first), last_ns=median(last), worst_first_ns=max(first), worst_last_ns=max(last)
        )
    cells = {}
    for cell in ("single", "dual"):
        subset = [r for r in rows if r["cell"] == cell and r["kind"] == "mixed"]
        pairs = []
        for _, group in groupby(subset, lambda r: (r["batch"], r["pair"])):
            durations = {r["arm"]: service.measures(r)["finish"] for r in group}
            pairs.append((durations["Z"], durations["S"]))
        saved = primary["cells"][cell]
        checks = influence(pairs)
        require(
            checks["pairs"] == saved["arms"]["Z"]["pulses"]
            and checks["all"]["median"] == saved["comparisons"]["finish"]["ratio"],
            "pair mismatch",
        )
        cells[cell] = checks
    return dict(paired=paired, ticks=ticks, partial=shortfalls, skew=by_arm, finish=cells)


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
