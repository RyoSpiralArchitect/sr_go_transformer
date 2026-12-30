# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Score the separate caller follow-up, including the dispatcher join."""
from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import sys

if __package__:
    from .paired import END, HERE, RUNS, check, load, probe, require, schedule, validate
else:
    from paired import END, HERE, RUNS, check, load, probe, require, schedule, validate

from order.analyze import journal


def read(rows, *, sequence=schedule, verify=validate):
    stream = iter(rows)
    start = next(stream)
    power = load(HERE.parent, "result.json")["environment"]["power"]
    require(start["event"] == "before", "missing preflight")
    initial = start["initial"]
    check(start, initial, power)
    last = start["offset"]
    low = start["memory"]["free_percent"]
    loads = {}

    def take(event, tag):
        nonlocal last, initial, low
        r = next(stream, None)
        require(r and r["event"] == event and r["run"] == tag, "incomplete schedule")
        require(r["offset"] > last, "time reversal")
        last = r["offset"]
        low = min(low, r["memory"]["free_percent"])
        if event == "ready":
            loads[tag] = r["memory"]["swapouts"] - initial["swapouts"]
            require(loads[tag] >= 0, "counter reversal")
            initial = r["memory"]
        check(r, initial, power)
        return r

    while last - start["offset"] < 30_000_000_000:
        take("stable", None)
    samples = {}
    for tag in RUNS:
        take("load", tag)
        ready = take("ready", tag)
        require(ready["loaded"] == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "wrong KV")
        while last - ready["offset"] < 10_000_000_000:
            take("stable", tag)
        samples[tag] = []
        for kind, pair, arm, key in sequence(tag):
            row = take("sample", tag)
            require(
                (row["kind"], row["pair"], row["arm"], row["key"]) == (kind, pair, arm, key), "order drift"
            )
            verify(tag[0], arm, key, row["sample"])
            samples[tag].append(row)
        require(take("after", tag)["parent"] == END["endpoint"], "changed parent")
    require(next(stream, None) is None, "trailing records")
    return samples, dict(
        replays=sum(map(len, samples.values())),
        power=power,
        minimum_free=low,
        initial_swapouts=start["initial"]["swapouts"],
        loading_swapouts=loads,
        final_swapouts=initial["swapouts"],
    )


def totals(s):
    out = dict(
        latest_start=0, dispatch=0, join=0, calls=0, fourth_last=0, tied=0, fourth_wall=0, other_wall=0
    )
    for step, joined in zip(s["Trace"], s["Joined"]):
        for jobs, span in zip(step, joined):
            finish = max(j[4] for j in jobs)
            out["calls"] += 1
            out["latest_start"] += max(j[4] - j[3] for j in jobs)
            out["dispatch"] += span
            out["join"] += span - finish
            out["fourth_last"] += max(range(4), key=lambda p: jobs[p][4]) == 3
            out["tied"] += sum(j[4] == finish for j in jobs) > 1
            out["fourth_wall"] += jobs[3][3]
            out["other_wall"] += sum(j[3] for j in jobs[:3])
    return out


def compare(pairs, value):
    ratios = []
    strata = dict(first=[], second=[], before=[], after=[])
    for run, a, b in pairs:
        x, y = (a, b) if a["arm"] == "A" else (b, a)
        ratio = Fraction(value(x["sample"]), value(y["sample"]))
        ratios.append(ratio)
        strata["first" if run[1] == "1" else "second"].append(ratio)
        strata["before" if x is a else "after"].append(ratio)
    require(len(ratios) == 24 and all(len(v) == 12 for v in strata.values()), "unbalanced pairs")
    return dict(
        ratio=float(median(ratios)),
        wins=sum(v < 1 for v in ratios),
        strata={k: float(median(v)) for k, v in strata.items()},
    )


def summarize(rows, mode):
    pairs, controls = [], []
    for tag in (mode + "1", mode + "2"):
        for a, b in zip(rows[tag][::2], rows[tag][1::2]):
            if a["kind"] == "control":
                controls.append(
                    dict(run=tag, arm=a["arm"], ratio=sum(b["sample"]["ns"]) / sum(a["sample"]["ns"]))
                )
            elif a["kind"] == "mixed":
                pairs.append((tag, a, b))
    stats = {}
    for arm in "QA":
        samples = [r["sample"] for _, x, y in pairs for r in (x, y) if r["arm"] == arm]
        ns = [n for s in samples for n in s["ns"]]
        stats[arm] = dict(
            steps=len(ns), median_ns=median(ns), worst_ns=max(ns), over100=sum(n > 100_000_000 for n in ns)
        )
        if mode == "G":
            groups = [totals(s) for s in samples]
            stats[arm]["trace"] = {k: sum(g[k] for g in groups) for k in groups[0]}
    out = dict(arms=stats, controls=controls)
    if mode == "G":
        for k in ("latest_start", "dispatch", "join"):
            out[k] = compare(pairs, lambda s: totals(s)[k])
    else:
        for name, f in (("typical", median), ("total", sum), ("maximum", max)):
            out[name] = compare(pairs, lambda s: f(s["ns"]))
        peak = out["maximum"]
        out["criteria_met"] = (
            max(out["typical"]["ratio"], out["total"]["ratio"]) <= 1.01
            and peak["ratio"] <= 0.98
            and peak["wins"] >= 16
            and max(peak["strata"].values()) < 1
            and stats["A"]["over100"] <= stats["Q"]["over100"]
        )
    return out


def score(folder=HERE):
    base = load(HERE.parent.parent, "B.json")
    binaries = {}
    for name in "GT":
        receipt = load(HERE, name + ".json")
        require(
            all(receipt[k] == base[k] for k in ("revision", "go", "fixture_sha256", "sources")), "base drift"
        )
        require(receipt["diagnostic"]["mode"] == name, "wrong executable")
        binaries[name] = receipt["binary_sha256"]
    require(len(set(binaries.values())) == 2, "duplicate executable")
    path, opener = journal(folder)
    with opener(path, "rb") as f:
        rows, env = read(map(json.loads, f))
    return dict(
        environment=env,
        ordinary=summarize(rows, "T"),
        diagnostic=summarize(rows, "G"),
        binaries=binaries,
        journal=probe.sha(path),
        sources={
            f: probe.sha(HERE / f)
            for f in (
                "protocol.md",
                "build_pair.py",
                "paired.py",
                "evaluate.py",
                "../panel.py",
                "../prepare.py",
            )
        },
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
