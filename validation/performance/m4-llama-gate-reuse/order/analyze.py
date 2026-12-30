# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the order crossover and split finishing times by actual range and send index."""
from fractions import Fraction
import gzip
import json
from pathlib import Path
from statistics import median
import sys

if __package__:
    from .panel import END, HERE, ORDERS, PARENT, RUNS, check, load, plan, probe, require, schedule, validate
else:
    from panel import END, HERE, ORDERS, PARENT, RUNS, check, load, plan, probe, require, schedule, validate


def read(rows):
    stream = iter(rows)
    first = next(stream)
    require(first["event"] == "preflight", "missing preflight")
    power, initial = first["power"], first["initial"]
    check(first, initial, power)
    last = first["offset"]
    low = first["memory"]["free_percent"]
    runs = {}
    count = 0
    loading = {}

    def take(event, name=None):
        nonlocal last, low, initial
        r = next(stream, None)
        require(r and r["event"] == event and r.get("run") == name, "incomplete schedule")
        require(r["offset"] > last, "time reversal")
        last = r["offset"]
        low = min(low, r["memory"]["free_percent"])
        if event == "ready":
            change = r["memory"]["swapouts"] - initial["swapouts"]
            require(change >= 0, "counter reversal")
            loading[name] = change
            initial = r["memory"]
        check(r, initial, power)
        return r

    while last - first["offset"] < 30_000_000_000:
        take("stable")
    for batch, mode in RUNS:
        label = mode + str(batch)
        take("before", label)
        ready = take("ready", label)
        require(ready["loaded"] == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "wrong KV")
        while last - ready["offset"] < 10_000_000_000:
            take("settle", label)
        runs[label] = []
        for kind, group, key in schedule(batch, mode):
            r = take("sample", label)
            require((r["kind"], r["group"], r["key"]) == (kind, group, key), "wrong order")
            validate(mode, r["sample"], plan(key))
            count += 1
            if kind != "warm":
                runs[label].append(r)
        require(take("after", label)["parent"] == END["endpoint"], "changed parent")
    require(next(stream, None) is None, "trailing records")
    return runs, dict(
        replays=count,
        power=power,
        minimum_free=low,
        initial_swapouts=first["initial"]["swapouts"],
        loading_swapouts=loading,
        final_swapouts=initial["swapouts"],
    )


def finish(jobs):
    return max(range(4), key=lambda k: jobs[k][4])


def odd_even(ns):
    # Every position and range appears once per dispatch.
    return (ns[0] + ns[2] - ns[1] - ns[3]) / 2


def breakdown(steps, cpu):
    if not steps:
        return dict(steps=0, calls=0)
    n = len(steps) * 28
    winners = {k: [0] * 4 for k in ("position", "range", "worker")}
    counts = [[0] * 4 for _ in range(4)]
    last = [[0] * 4 for _ in range(4)]
    by_position = {k: [0] * 4 for k in ("start", "wall", "finish")}
    if cpu:
        by_position["cpu"] = [0] * 4
    by_range = {k: [0] * 4 for k in by_position}
    ties = 0
    latest = {k: dict(position02=0, range02=0, unique=0, same_as_finish=0) for k in by_position}
    distinct = 0
    for ns, layers in steps:
        for jobs in layers:
            k = finish(jobs)
            distinct += len({job[1] for job in jobs}) == 4
            # Supplement the prespecified last-finish share with unique extrema.
            for field, counts_for in latest.items():
                values = [
                    j[4] - j[3] if field == "start" else j[{"cpu": 2, "wall": 3, "finish": 4}[field]]
                    for j in jobs
                ]
                if values.count(max(values)) == 1:
                    pos = values.index(max(values))
                    counts_for["unique"] += 1
                    counts_for["position02"] += int(pos in (0, 2))
                    counts_for["range02"] += int(jobs[pos][0] in (0, 2))
                    counts_for["same_as_finish"] += int(pos == k)
            idx, wid, _, _, end = jobs[k]
            ties += sum(job[4] == end for job in jobs) > 1
            winners["position"][k] += 1
            winners["range"][idx] += 1
            winners["worker"][wid] += 1
            last[k][idx] += 1
            for pos, (region, worker, thread, wall, end) in enumerate(jobs):
                counts[pos][region] += 1
                values = dict(start=end - wall, wall=wall, finish=end, cpu=thread)
                for key in by_position:
                    by_position[key][pos] += values[key]
                    by_range[key][region] += values[key]
    require(all(v == n // 4 for row in counts for v in row), "unbalanced position and range")
    out = dict(
        steps=len(steps),
        median_ns=median(ns for ns, _ in steps),
        calls=n,
        ties=ties,
        last=winners,
        unique_extrema=latest,
        distinct_workers=distinct,
        cell_count=n // 4,
        cell_last=last,
    )
    for axis, totals in (("position", by_position), ("range", by_range)):
        hits = winners[axis]
        out[axis] = dict(
            share02=(hits[0] + hits[2]) / n,
            means_ns={k: [a / n for a in v] for k, v in totals.items()},
            delta02_ns={k: odd_even(v) / n for k, v in totals.items()},
        )
    return out


def describe(rows, cpu):
    def steps(r):
        return list(zip(r["sample"]["ns"], r["sample"]["Trace"]))

    data = [s for row in rows for s in steps(row)]
    per_replay = []
    for row in rows:
        rec = breakdown(steps(row), cpu)
        per_replay.append([rec[k]["share02"] for k in ("position", "range")])
    diffs = [p - r for p, r in per_replay]
    return dict(
        all=breakdown(data, cpu),
        slow=breakdown([s for s in data if s[0] > 100_000_000], cpu),
        normal=breakdown([s for s in data if s[0] <= 100_000_000], cpu),
        position_minus_range=dict(
            median=median(diffs),
            positive=sum(v > 0 for v in diffs),
            negative=sum(v < 0 for v in diffs),
            replays=len(diffs),
        ),
    )


def classify(processes):
    for axis, other in (("position", "range"), ("range", "position")):
        if all(r[axis]["share02"] >= 0.60 and 0.45 <= r[other]["share02"] <= 0.55 for r in processes):
            return axis
    return "inconclusive"


def ordinary(runs):
    groups, controls = [], []
    for batch in (1, 2):
        rows = runs["N" + str(batch)]
        for idx in range(1, 13):
            group = [r for r in rows if r["group"] == idx]
            mixed = {r["key"]: r["sample"]["ns"] for r in group if r["kind"] == "mixed"}
            require(mixed.keys() == ORDERS.keys(), "missing order")
            groups.append((batch, mixed))
            pair = [r for r in group if r["kind"] == "control"]
            if pair:
                a, b = pair
                controls.append(
                    dict(
                        batch=batch, arm=a["key"], total_ratio=sum(b["sample"]["ns"]) / sum(a["sample"]["ns"])
                    )
                )
    stats, contrasts = {}, {}
    for key in ORDERS:
        seq = [d[key] for _, d in groups]
        ns = [n for s in seq for n in s]
        stats[key] = dict(
            steps=len(ns), median_ns=median(ns), worst_ns=max(ns), over100=sum(n > 100_000_000 for n in ns)
        )
        if key == "I":
            continue
        metrics = {}
        for name, fn in (("typical", median), ("total", sum), ("maximum", max)):
            ratios = []
            subsets = dict(pass1=[], pass2=[], before=[], after=[])
            for batch, group in groups:
                value = Fraction(fn(group[key]), fn(group["I"]))
                order = list(group)
                subsets["pass" + str(batch)].append(value)
                subsets["before" if order.index(key) < order.index("I") else "after"].append(value)
                ratios.append(value)
            require(len(ratios) == 24 and all(len(v) == 12 for v in subsets.values()), "unbalanced timing")
            ratio = median(ratios)
            wins = sum(r < 1 for r in ratios)
            strata = {k: median(v) for k, v in subsets.items()}
            ok = ratio <= Fraction(101, 100)
            if name == "maximum":
                ok = ratio <= Fraction(98, 100) and wins >= 16 and max(strata.values()) < 1
            metrics[name] = dict(
                ratio=float(ratio), wins=wins, passed=ok, strata={k: float(v) for k, v in strata.items()}
            )
        count_ok = stats[key]["over100"] <= stats["I"]["over100"]
        contrasts[key] = dict(
            metrics=metrics, count_ok=count_ok, passed=count_ok and all(m["passed"] for m in metrics.values())
        )
    return dict(controls=controls, arms=stats, vs_identity=contrasts)


def journal(folder):
    """Read the local collection file or the compressed archive."""
    raw, archived = folder / "journal.jsonl", folder / "journal.jsonl.gz"
    require(raw.is_file() != archived.is_file(), "expected exactly one journal")
    return (raw, open) if raw.is_file() else (archived, gzip.open)


def score(folder=HERE):
    baseline = load(PARENT, "B.json")
    binaries = {}
    for mode in "LFN":
        receipt = load(HERE, mode + ".json")
        require(
            all(receipt[k] == baseline[k] for k in ("go", "revision", "sources", "fixture_sha256")),
            "baseline drift",
        )
        require(receipt["diagnostic"]["mode"] == mode, "wrong executable")
        binaries[mode] = receipt["binary_sha256"]
    require(len(set(binaries.values())) == 3, "duplicate build")
    path, opener = journal(folder)
    with opener(path, "rb") as f:
        runs, guard = read(map(json.loads, f))
    diagnostics = {k: describe(v, k[0] == "L") for k, v in runs.items() if k[0] != "N"}
    verdict = {m: classify([diagnostics[m + s]["all"] for s in "12"]) for m in "LF"}
    return dict(
        environment=guard,
        association=verdict,
        ordinary=ordinary(runs),
        diagnostics=diagnostics,
        binaries=binaries,
        journal=probe.sha(path),
        sources={
            f: probe.sha(HERE / f)
            for f in (
                "protocol.md",
                "recovery.md",
                "analyze.py",
                "panel.py",
                "prepare.py",
                "dispatch.go.txt",
                "record.go.txt",
            )
        },
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
