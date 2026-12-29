# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Account for dual elapsed time on exactly the same three-way observations."""

import json
from itertools import groupby
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
if __package__:
    from . import sweep
else:
    import sweep
from order.residency.attention.row.waits import impact
from order.panel import require, load


def analyze(folder, order):
    data, env = sweep.read(folder, order)
    faults = [
        dict(batch=0, cell=r["cell"], arm=r["arm"], io=r["io"]) for r in env["readiness"] if any(r["io"])
    ]
    for cell, rows in data.items():
        for r in rows:
            for step, io in enumerate(r["sample"]["IO"], 1):
                if any(io):
                    faults.append(
                        dict(batch=r["batch"], cell=cell, pair=r["pair"], arm=r["arm"], step=step, io=io)
                    )
    triples, peers = [], []
    for (batch, idx), events in groupby(data["dual"], lambda r: (r["batch"], r["pair"])):
        group = list(events)
        if not idx or len(group) != 3:
            continue
        by = {r["arm"]: r["sample"]["ns"] for r in group}
        require(set(by) == set("ZNA"), "incomplete mixed group")
        triples.append(by)
        # Retain the other two observations around each arm's worst
        # individual step. CPU here covers all threads in the process.
        peers.append(
            dict(
                batch=batch,
                pair=idx,
                order="".join(by),
                arms={
                    r["arm"]: dict(
                        wall_ns=sum(r["sample"]["ns"]),
                        cpu_ns=sum(map(sum, r["sample"]["CPU"])),
                        maximum_ns=max(r["sample"]["ns"]),
                        step=1 + r["sample"]["ns"].index(max(r["sample"]["ns"])),
                    )
                    for r in group
                },
            )
        )
    require(len(triples) == 24, "coverage")
    metrics = {}
    for earlier, later in (("Z", "N"), ("N", "A"), ("Z", "A")):
        pairs = [(g[earlier], g[later]) for g in triples]
        whole = impact.describe([(sum(a), sum(b)) for a, b in pairs])
        metrics[earlier + later] = dict(
            whole=whole,
            net_ns=whole["saved_ns"] - whole["lost_ns"],
            first=impact.describe([(a[0], b[0]) for a, b in pairs]),
            following_six=impact.describe([(sum(a[1:]), sum(b[1:])) for a, b in pairs]),
        )
    require(metrics["ZN"]["net_ns"] + metrics["NA"]["net_ns"] == metrics["ZA"]["net_ns"], "unequal groups")
    peaks = {a: max(peers, key=lambda g: g["arms"][a]["maximum_ns"]) for a in "ZNA"}
    return dict(io=faults, dual=metrics, peaks=peaks)


def score(root):
    decision = sweep.score(root)
    require(decision == load(root, "result.json"), "different decision")
    result = {name: analyze(root / name, name) for name in sweep.ORDERS}
    for name in sweep.ORDERS:
        for ref, primary in decision["runs"][name]["by_reference"].items():
            whole = result[name]["dual"][ref + "A"]["whole"]
            expected = primary["cells"]["dual"]["ratios"]["total"]
            for arm, stats in primary["cells"]["dual"]["arms"].items():
                top = result[name]["peaks"][arm]["arms"][arm]
                require(top["maximum_ns"] == stats["worst_ns"], "wrong peak")
            require(
                whole["all"]["median"] == expected["ratio"] and whole["wins"] == expected["wins"],
                "ratio drift",
            )
    return result


if __name__ == "__main__":
    print(json.dumps(score(HERE), indent=2))
