# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay four notification routes against equal-work and timing controls."""
from collections import Counter
from fractions import Fraction
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys

if __package__:
    from .notify import ARMS, HERE, panel, require, schedule, validate
else:
    from notify import ARMS, HERE, panel, require, schedule, validate
from order.caller import evaluate

CONTRASTS = ("DS", "SQ", "DQ", "PQ")


def distribution(ns):
    sorted_ns = sorted(ns)
    return dict(median_ns=median(sorted_ns), p95_ns=sorted_ns[(95 * len(sorted_ns) - 1) // 100])


def dispatch(layer, joined):
    delay = [j[6] - j[4] for j in layer]
    start = [j[6] for j in layer]
    finish = [j[7] for j in layer]
    return dict(
        delay=delay,
        start=start,
        finish=finish,
        latest_delay=max(delay),
        latest_start=max(start),
        spread=max(start) - min(start),
        dispatch=joined,
        tail=joined - max(finish),
        contrast=(delay[0] + delay[2] - delay[1] - delay[3]) / 2,
    )


def extreme(jobs, vectors):
    counts = dict(position=[0] * 4, worker=[0] * 4, region=[0] * 4)
    ties = 0
    unique02 = 0
    for layer, v in zip(jobs, vectors):
        p = v.index(max(v))
        counts["position"][p] += 1
        counts["worker"][layer[p][1]] += 1
        counts["region"][layer[p][0]] += 1
        if v.count(v[p]) > 1:
            ties += 1
        elif p % 2 == 0:
            unique02 += 1
    n = len(jobs)
    return dict(
        **counts,
        ties=ties,
        share02=sum(counts["position"][::2]) / n,
        unique_share02=unique02 / (n - ties) if n > ties else None,
    )


def layers(sample):
    for step in sample["Trace"]:
        yield from zip(step["Jobs"], step["Joined"])


def start_patterns(measures):
    """Describe the observed start order independently of pre-send lag."""
    orders = Counter()
    earliest = [0] * 4
    aligned = 0
    for m in measures:
        starts = m["start"]
        if len(set(starts)) == 4:
            order = sorted(range(4), key=starts.__getitem__)
            orders["".join(str(i + 1) for i in order)] += 1
            earliest[order[0]] += 1
        finish, delay = m["finish"], m["delay"]
        aligned += finish.index(max(finish)) == delay.index(max(delay))
    return dict(
        order_one_based=dict(sorted(orders.items())),
        tied_starts=len(measures) - sum(orders.values()),
        earliest=earliest,
        latest_delay_also_last=aligned,
    )


def diagnostics(samples):
    calls = [(jobs, dispatch(jobs, span)) for s in samples for jobs, span in layers(s)]
    jobs, measures = zip(*calls)
    n = len(jobs)
    columns = []
    for p in range(4):
        col = [layer[p] for layer in jobs]
        require(all(sum(j[0] == r for j in col) * 4 == n for r in range(4)), "unbalanced range")
        columns.append(
            dict(
                pre_to_start=distribution(j[6] - j[4] for j in col),
                post_to_start=distribution(j[6] - j[5] for j in col),
                send=distribution(j[5] - j[4] for j in col),
                absolute_start=distribution(j[6] for j in col),
                callback=distribution(j[7] - j[6] for j in col),
                before_return=sum(j[6] < j[5] for j in col),
                worker_counts=[sum(j[1] == w for j in col) for w in range(4)],
            )
        )
    extremes = {name: extreme(jobs, [m[name] for m in measures]) for name in ("delay", "start", "finish")}
    stats = {
        key: distribution(m[key] for m in measures)
        for key in ("latest_delay", "latest_start", "spread", "dispatch", "tail", "contrast")
    }
    stats["contrast"]["mean_ns"] = sum(m["contrast"] for m in measures) / n
    return dict(
        calls=n,
        positions=columns,
        latest=extremes,
        descriptive=start_patterns(measures),
        timing=stats,
        four_workers=sum(len({j[1] for j in layer}) == 4 for layer in jobs),
    )


def measures(sample, mode):
    ns = sample["ns"]
    if mode == "T":
        return dict(typical=median(ns), total=sum(ns), maximum=max(ns))
    keys = ("latest_delay", "latest_start", "spread", "dispatch")
    values = [dispatch(jobs, span) for jobs, span in layers(sample)]
    return {k: sum(m[k] for m in values) for k in keys}


def compare(groups, contrast, mode):
    a, b = contrast
    metrics = {}
    for name in groups[0][1][a]:
        pairs = []
        strata = dict(first=[], second=[], before=[], after=[])
        for batch, values in groups:
            ratio = Fraction(values[a][name], values[b][name])
            pairs.append(ratio)
            strata["first" if batch == 1 else "second"].append(ratio)
            order = list(values)
            strata["before" if order.index(a) < order.index(b) else "after"].append(ratio)
        require(len(pairs) == 24 and all(len(v) == 12 for v in strata.values()), "unbalanced pairs")
        ratio = median(pairs)
        split = {k: median(v) for k, v in strata.items()}
        wins = sum(r < 1 for r in pairs)
        metrics[name] = dict(ratio=float(ratio), wins=wins, strata={k: float(v) for k, v in split.items()})
        if mode == "T":
            metrics[name]["passed"] = (
                ratio <= Fraction(98, 100) and wins >= 16 and max(split.values()) < 1
                if name == "maximum"
                else ratio <= Fraction(101, 100)
            )
    return metrics


def ordinary(samples):
    steps = [t for s in samples for t in s["ns"]]
    return dict(
        steps=len(steps),
        over100=sum(t > 100_000_000 for t in steps),
        worst_ns=max(steps),
        median_of_medians_ns=median(median(s["ns"]) for s in samples),
        median_of_maxima_ns=median(max(s["ns"]) for s in samples),
        median_total_ns=median(sum(s["ns"]) for s in samples),
        forwards_per_second=len(steps) * 1e9 / sum(steps),
        allocation_counts=[s["allocations"] for s in samples],
        allocation_bytes=[s["bytes"] for s in samples],
    )


def summarize(rows, mode):
    groups, controls = [], []
    per_arm = {a: [] for a in ARMS}
    passes = {}
    for batch in (1, 2):
        tag = mode + str(batch)
        runs = rows[tag]
        samples = {a: [] for a in ARMS}
        for i in range(1, 13):
            group = {}
            pair = []
            for r in runs:
                if r["pair"] != i:
                    continue
                arm, s = r["arm"], r["sample"]
                if r["kind"] == "control":
                    pair.append((arm, sum(s["ns"])))
                elif r["kind"] == "mixed":
                    group[arm] = measures(s, mode)
                    samples[arm].append(s)
                    per_arm[arm].append(s)
            if pair:
                (a, x), (b, y) = pair
                require(a == b, "different control routes")
                controls.append(dict(tag=tag, arm=a, total_ratio=y / x))
            groups.append((batch, group))
        passes[tag] = {a: (ordinary(v) if mode == "T" else diagnostics(v)) for a, v in samples.items()}
    require(
        len(controls) == 8 and sorted(tuple(q) for _, q in groups) == sorted(permutations(ARMS)), "quartets"
    )
    arms = {a: (ordinary(v) if mode == "T" else diagnostics(v)) for a, v in per_arm.items()}
    if mode == "G":
        for arm in "DP":
            rotations = {}
            for offset in range(4):
                calls = [layer for s in per_arm[arm] if s["Rotation"] == offset for layer, _ in layers(s)]
                require(len(calls) == 1176, "rotation drift")
                rotations[str(offset)] = extreme(calls, [[j[6] - j[4] for j in job] for job in calls])
            arms[arm]["delay_by_rotation"] = rotations
    compares = {}
    for name in CONTRASTS:
        metrics = compare(groups, name, mode)
        result = dict(metrics=metrics)
        if mode == "T":
            count_ok = arms[name[0]]["over100"] <= arms[name[1]]["over100"]
            result.update(count_ok=count_ok, passed=count_ok and all(m["passed"] for m in metrics.values()))
        compares[name] = result
    result = dict(arms=arms, passes=passes, comparisons=compares, controls=controls)
    if mode == "T":
        result["replication_screen"] = dict(
            D=compares["DS"]["passed"] and compares["DQ"]["passed"], P=compares["PQ"]["passed"]
        )
    return result


def score(folder=HERE):
    base = panel.load(HERE.parents[1], "B.json")
    binaries = {}
    for mode in "GT":
        receipt = panel.load(HERE, mode + ".json")
        require(
            all(receipt[k] == base[k] for k in ("revision", "go", "fixture_sha256", "sources")), "build drift"
        )
        require(receipt["diagnostic"]["mode"] == mode, "mode drift")
        require(("channel_lag.go" in receipt["diagnostic"]["files"]) == (mode == "G"), "wrong probe build")
        binaries[mode] = receipt["binary_sha256"]
    require(binaries["G"] != binaries["T"], "duplicate executable")
    path, opener = evaluate.journal(folder)
    with opener(path, "rb") as f:
        rows, env = evaluate.read(map(json.loads, f), sequence=schedule, verify=validate)
    require(env["replays"] == 240, "replay count")
    footprints = set(r["sample"]["workspace_bytes"] for series in rows.values() for r in series)
    require(len(footprints) == 1, "workspace changed")
    files = (
        "protocol.md",
        "build_channels.py",
        "route.go.txt",
        "lag.go.txt",
        "verify.go.txt",
        "notify.py",
        "score_channels.py",
        "../panel.py",
        "../prepare.py",
        "../caller/paired.py",
        "../caller/evaluate.py",
    )
    return dict(
        environment=env,
        workspace_bytes=footprints.pop(),
        ordinary=summarize(rows, "T"),
        diagnostic=summarize(rows, "G"),
        binaries=binaries,
        journal=panel.probe.sha(path),
        sources={f: panel.probe.sha(HERE / f) for f in files},
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
