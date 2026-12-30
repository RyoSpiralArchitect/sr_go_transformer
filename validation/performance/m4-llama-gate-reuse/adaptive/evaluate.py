# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay balanced handoff timings and the separate activation witness."""
from collections import Counter
import json

if __package__:
    from .adaptive_panel import AC, BATTERY, HERE, ORDERS, PARENT, load, probe, require
else:
    from adaptive_panel import AC, BATTERY, HERE, ORDERS, PARENT, load, probe, require
from hybrid.replay import summarize
from tail.panel import SIG, phase


def records(folder, name, power):
    for point in ("before", "after"):
        require((folder/f"{name}-{point}").read_text().strip() == power, "power changed")
    initial = load(folder, name+"-memory.json")
    phase.fixed.check_memory(initial, initial)
    rows = list(map(json.loads, (folder/(name+".jsonl")).read_bytes().splitlines()))
    expected = [(i, arm) for i, order in enumerate(ORDERS[name]) for arm in order]
    require([(r["pair"], r["arm"]) for r in rows] == expected, "schedule drift")
    for r in rows:
        phase.fixed.check_memory(r["memory"], initial)
        sample = r["sample"]
        require(sample["signature"] == SIG, "output drift")
        require(len(sample["ns"]) == 7 and all(type(n) is int and n > 0 for n in sample["ns"]), "times")
        require("Workers" not in sample and "Stats" not in sample, "unexpected clocks")
        require(("Activity" in sample) == (name == "witness"), "mixed panels")
        if name == "witness":
            check_activity(sample["Activity"])
    return [r for r in rows if r["pair"]]


def check_activity(activity):
    require(len(activity) == 7, "step count")
    for calls, helped, chunks in activity:
        # Each donor can give up one chunk. A lane receiving help cannot help another.
        require(all(type(n) is int for n in (calls, helped, chunks)) and calls == 28
                and 0 <= helped <= calls and helped <= chunks <= 2*helped, "invalid handoffs")


def witness(rows):
    steps = [step for row in rows for step in row["sample"]["Activity"]]
    calls, helped, chunks = map(sum, zip(*steps))
    return dict(steps=len(steps), calls=calls, helped=helped, untouched=calls-helped, chunks=chunks,
                tiles_moved=8*chunks, tiles_total=256*calls,
                steps_with_help=sum(h > 0 for _, h, _ in steps),
                chunks_per_step=dict(sorted(Counter(str(n) for _, _, n in steps).items())))


def timing(panels):
    # The frozen hybrid scorer expects B,C,H for reference 1, reference 2 and candidate.
    to_prior = str.maketrans("BHS", "BCH")
    from_prior = str.maketrans("BCH", "BHS")
    groups, controls = [], []
    for name, rows in panels.items():
        for i, order in enumerate(ORDERS[name][1:], 1):
            ns = [r["sample"]["ns"] for r in rows if r["pair"] == i]
            if len(order) == 2:
                controls.append(dict(panel=name, order=order, total_ratio=sum(ns[1])/sum(ns[0])))
            else:
                mapped = order.translate(to_prior)
                groups.append((name, mapped, dict(zip(mapped, ns))))
    result = summarize(groups, controls)
    for section in ("arms", "comparisons"):
        result[section] = {k.translate(from_prior): v for k, v in result[section].items()}
    for reference in result["comparisons"].values():
        for metric in reference["metrics"].values():
            metric["strata"] = {k.replace("H_", "S_"): v for k, v in metric["strata"].items()}
    result["criteria_met"] = result.pop("advance")
    return result


def score(folder=HERE):
    base = load(PARENT, "B.json")
    builds = {"B": base, "H": load(PARENT/"hybrid", "H.json"),
              "S": load(folder, "S.json"), "W": load(folder, "W.json")}
    require(len({b["binary_sha256"] for b in builds.values()}) == 4, "duplicate binary")
    for arm, b in builds.items():
        require(all(b[k] == base[k] for k in ("revision", "go", "sources", "fixture_sha256")), "base drift")
        require((b["fixture_files"] == base["fixture_files"]) == (arm != "W"), "fixture drift")
        if arm in ("S", "W"):
            diag = b["diagnostic"]
            require(diag["arm"] == arm and diag["fragment"] == probe.sha(HERE/"handoff.go.txt"),
                    "wrong candidate")
    power = (folder/"forward-before").read_text().strip()
    require(power in (AC, BATTERY), "power source")
    data = {n: records(folder, n, power) for n in ORDERS}
    counts = witness(data.pop("witness"))
    return dict(power=power, timing=timing(data), witness=counts,
                journals={n: probe.sha(folder/(n+".jsonl")) for n in ORDERS},
                sources={n: probe.sha(HERE/n) for n in ("protocol.md", "adaptive_panel.py", "handoff.go.txt")})


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
