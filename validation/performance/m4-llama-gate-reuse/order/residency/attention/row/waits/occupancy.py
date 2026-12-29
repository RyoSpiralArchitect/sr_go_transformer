# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""Split each traced forward by layer, completion, running workers and unblocks."""

from collections import defaultdict
import json
from pathlib import Path
from statistics import mean
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import archive, one, overlap, report, tails
from order.panel import load, require


def partition(d, wall, cpu):
    """Classify a nanosecond once, even if several workers were runnable."""
    partial = ("one", "two", "three")
    waiting = dict(
        four=d["four"],
        **{k: d[k] - d["wake_with_" + k] for k in partial},
        wake_with_running=sum(d["wake_with_" + k] for k in partial),
        wake_alone=d["no_worker_wake"],
        preempt_alone=d["no_worker_preempt"],
        no_worker_other=d["no_worker"] - d["no_worker_wake"] - d["no_worker_preempt"],
    )
    require(
        sum(waiting.values()) == d["wait"]
        and waiting["wake_with_running"] + waiting["wake_alone"] == d["wake_and_wait"],
        "completion partition",
    )
    parts = dict(
        **waiting,
        owner_ready=d["owner_ready"],
        other_in_layers=d["layer"] - d["wait"] - d["owner_ready"],
        outside=wall - d["layer"],
    )
    require(min(parts.values()) >= 0 and sum(parts.values()) == wall, "overlapping time")
    return dict(wall=wall, cpu=cpu, **parts)


def describe(rows):
    by_arm = defaultdict(list)
    for r in rows:
        sample = r["sample"]
        for d, ns, cpu in zip(r["spans"], sample["ns"], sample["CPU"], strict=True):
            by_arm[r["arm"]].append(partition(d, ns, sum(cpu)))
    require(by_arm and all(len(v) == 28 for v in by_arm.values()), "step count")
    return {k: tails.describe(v) for k, v in by_arm.items()}


def earlier():
    """Use only the original K trace. Check all groups, including warmups."""
    rows = report.read("K")[1]
    raw = load(HERE / "overlap", "K.json")
    expected = load(HERE / "overlap", "result.json")["K"]["arms"]
    require(overlap.summarize("K", raw, rows) == expected, "changed K trace")
    mixed = []
    for i, row in enumerate(rows):
        if row["cell"] == "dual" and row["kind"] == "mixed":
            spans = [dict(zip(overlap.COLUMNS, v)) for v in raw["steps"][i * 7 : i * 7 + 7]]
            mixed.append(dict(**row, spans=spans))
    return describe(mixed)


def job_quarters(rows, count):
    """Select by whole step before looking at any individual projection."""
    grouped = defaultdict(list)
    for row in rows:
        for i, phases in enumerate(row["path"]):
            s = tails.partition(row, i)
            # Four jobs per group. "body" is the last finisher's elapsed
            # callback, which may be shorter than a worker that began earlier.
            s["mean_job"] = sum(v[archive.COLUMNS.index("work")] for v in phases.values()) / 4
            grouped[row["arm"]].append((s, phases))

    def average(records):
        selected, paths = zip(*records)
        means = {k: mean(s[k] for s in selected) for k in selected[0]}
        require(all(p.keys() == paths[0].keys() for p in paths), "varying phase set")
        phases = {
            name: dict(
                last=mean(p[name][archive.COLUMNS.index("body")] for p in paths),
                mean_job=mean(p[name][archive.COLUMNS.index("work")] for p in paths) / 4,
            )
            for name in paths[0]
        }
        return dict(means_ns=means, phase_ns=phases)

    result = {}
    for arm, entries in grouped.items():
        require(len(entries) == 4 * count, "wrong job count")
        entries.sort(key=lambda t: t[0]["wall"])
        result[arm] = dict(
            count=count, fast=average(entries[:count]), slow=average(entries[-count:]), all=average(entries)
        )
    return result


def score(root=HERE / "one"):
    rows, _ = one.read(root / "trace", "trace")
    clocks, _ = one.read(root / "clocks", "clocks")
    return dict(
        K=dict(dual=earlier()),
        X=dict(dual=job_quarters(tails.mixed("X"), 14)),
        jobs={
            cell: job_quarters([r for r in clocks if r["cell"] == cell and r["pair"]], 7)
            for cell in one.paired_trace.CELLS
        },
        compact={
            cell: describe([r for r in rows if r["cell"] == cell and r["pair"]])
            for cell in one.paired_trace.CELLS
        },
    )


if __name__ == "__main__":
    print(json.dumps(score(*map(Path, sys.argv[1:])), indent=2))
