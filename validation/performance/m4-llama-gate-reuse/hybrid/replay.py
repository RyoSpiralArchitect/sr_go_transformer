# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay paired hybrid comparisons without model weights."""
import json
from fractions import Fraction
from statistics import median

if __package__:
    from .hybrid_panel import AC, BATTERY, HERE, PARENT, SETS, load, probe, require
else:
    from hybrid_panel import AC, BATTERY, HERE, PARENT, SETS, load, probe, require
from tail.panel import SIG, phase


def validated_rows(folder, name):
    initial = load(folder, name+"-memory.json")
    phase.fixed.check_memory(initial, initial)
    rows = list(map(json.loads, (folder/(name+".jsonl")).read_bytes().splitlines()))
    expected = [(i, arm) for i, order in enumerate(SETS[name]) for arm in order]
    require([(r["pair"], r["arm"]) for r in rows] == expected, "schedule drift")
    for r in rows:
        phase.fixed.check_memory(r["memory"], initial)
        sample = r["sample"]
        require(sample["signature"] == SIG, "output drift")
        require(len(sample["ns"]) == 7 and all(type(v) is int and v > 0 for v in sample["ns"]), "times")
        require("Workers" not in sample and "Stats" not in sample, "instrumented replay")
    return rows


def panel(folder, name, power=AC):
    for point in ("before", "after"):
        require((folder/f"{name}-{point}").read_text().strip() == power, "power changed")
    rows = validated_rows(folder, name)
    triplets, controls = [], []
    for i, order in enumerate(SETS[name][1:], 1):
        group = [r["sample"]["ns"] for r in rows if r["pair"] == i]
        if len(order) == 2:
            controls.append(dict(panel=name, order=order, total_ratio=sum(group[1])/sum(group[0])))
        else:
            triplets.append((name, order, dict(zip(order, group))))
    return triplets, controls


def compare(triplets, ref):
    result = {}
    for key, fn in (("typical", median), ("total", sum), ("maximum", max)):
        ratios = []
        strata = {k: [] for k in (*SETS, "H_before_reference", "H_after_reference")}
        for name, order, group in triplets:
            value = Fraction(fn(group["H"]), fn(group[ref]))
            ratios.append(value)
            strata[name].append(value)
            strata["H_before_reference" if order.index("H") < order.index(ref) else "H_after_reference"].append(value)
        require(len(ratios) == 24 and all(len(v) == 12 for v in strata.values()), "unbalanced comparison")
        middle = median(ratios)
        wins = sum(x < 1 for x in ratios)
        by_group = {k: median(v) for k, v in strata.items()}
        if key == "maximum":
            passed = middle <= Fraction(98, 100) and wins >= 16 and max(by_group.values()) < 1
        else:
            passed = middle <= Fraction(101, 100)
        result[key] = dict(ratio=float(middle), wins=wins, passed=passed,
                           strata={k: float(v) for k, v in by_group.items()})
    return result


def summarize(triplets, controls):
    stats = {}
    for arm in "BCH":
        samples = [g[arm] for _, _, g in triplets]
        steps = [n for sample in samples for n in sample]
        stats[arm] = dict(steps=len(steps), over100=sum(n > 100_000_000 for n in steps),
                          worst_ns=max(steps), median_of_maxima_ns=median(map(max, samples)),
                          median_of_medians_ns=median(map(median, samples)), median_total_ns=median(map(sum, samples)))
    comparisons = {}
    for ref in "BC":
        metrics = compare(triplets, ref)
        count_ok = stats["H"]["over100"] <= stats[ref]["over100"]
        comparisons[ref] = dict(metrics=metrics, count_ok=count_ok,
                                passed=count_ok and all(m["passed"] for m in metrics.values()))
    return dict(arms=stats, comparisons=comparisons, controls=controls,
                advance=all(c["passed"] for c in comparisons.values()))


def score(folder=HERE):
    base, dynamic, hybrid = load(PARENT, "B.json"), load(PARENT/"ac", "C.json"), load(folder, "H.json")
    require(all(base[k] == dynamic[k] == hybrid[k] for k in
                ("revision", "go", "sources", "fixture_sha256", "fixture_files")), "input mismatch")
    require(len({r["binary_sha256"] for r in (base, dynamic, hybrid)}) == 3, "duplicate binary")
    overlay = hybrid["diagnostic"]
    require(overlay["arm"] == "H" and overlay["fragment"] == probe.sha(HERE/"share.go.txt"),
            "wrong variant")
    power = (folder/"forward-before").read_text().strip()
    require(power in (AC, BATTERY), "unknown power state")
    triplets, controls = [], []
    for name in SETS:
        rows, pairs = panel(folder, name, power)
        triplets.extend(rows)
        controls.extend(pairs)
    result = summarize(triplets, controls)
    result["power"] = power
    result["timing_criteria_met"] = result.pop("advance")
    result["advance"] = result["timing_criteria_met"] and power == AC
    result["journals"] = {n: probe.sha(folder/(n+".jsonl")) for n in SETS}
    result["sources"] = {n: probe.sha(HERE/n) for n in ("protocol.md", "recovery.md", "hybrid_panel.py", "share.go.txt")}
    return result


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
