# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the predeclared crossover without a model or Go toolchain."""
import json
from pathlib import Path
from statistics import median, mean
import sys

if __package__:
    from .panel import HERE, PARENT, SETS, SIG, check, load, probe, require, schedule
else:
    from panel import HERE, PARENT, SETS, SIG, check, load, probe, require, schedule

PARTS = ("Start", "CPU", "Residual", "Join")


def split(ns, trace):
    require(set(trace) == {"Gate", "Other"}, "missing dispatch group")
    parts = {}
    for name, span in trace.items():
        require(set(span) == {*PARTS, "Calls", "Jobs", "AllCPU"} and
                all(type(n) is int for n in span.values()), "invalid clock fields")
        require(0 < span["Calls"]*2 <= span["Jobs"] <= span["Calls"]*4, "invalid coverage")
        if name == "Gate":
            require(span["Calls"] == 28 and span["Jobs"] == 112, "Gate coverage")
        require(span["AllCPU"] >= span["CPU"] > 0 and span["CPU"] + span["Residual"] > 0
                and min(span["Start"], span["Join"]) >= 0, "invalid clocks")
        for k in PARTS:
            parts[name+k] = span[k]
    parts["Outside"] = ns - sum(parts.values())
    require(parts["Outside"] >= 0, "overlapping dispatches")
    parts["AllCPU"] = sum(s["AllCPU"] for s in trace.values())
    parts["Step"] = ns
    return parts


def decode(rows):
    it = iter(rows)
    mixed, controls = [], []
    initial = rows[0]["initial"]
    last = 0
    shape = set()

    def take(event):
        nonlocal last
        row = next(it, None)
        require(row and row["event"] == event and row["launch"] == launch, "incomplete schedule")
        require(row["offset"] > last, "time reversal")
        last = row["offset"]
        check(row, initial)
        return row

    for i, launch in enumerate(SETS):
        require(take("before")["initial"] == initial, "changed memory baseline")
        take("ready")
        for group, order in enumerate(schedule(launch)):
            pair = []
            for pos, arm in enumerate(order):
                r = take("decode")
                require((r["group"], r["pos"], r["arm"]) == (group, pos, arm), "incorrect order")
                sample = r["sample"]
                ns = sample["ns"]
                require(sample["signature"] == SIG, "output drift")
                require(len(ns) == 7 and all(type(n) is int and n > 0 for n in ns), "invalid duration")
                require(("Trace" in sample) == (arm == "D"), "clock leak")
                if arm == "D":
                    require(len(sample["Trace"]) == 7, "short trace")
                    for t in sample["Trace"]:
                        shape.add((t["Other"]["Calls"], t["Other"]["Jobs"]))
                pair.append(sum(ns))
                for step, n in enumerate(ns):
                    info = split(n, sample["Trace"][step]) if arm == "D" else None
                    if group and len(order) == 3:
                        mixed.append(dict(launch=launch, direction=launch[0], half=i//2, pos=pos,
                                          arm=arm, group=group, step=step, ns=n, detail=info))
            if len(order) == 2:
                controls.append(dict(launch=launch, arm=order[0], ratio=pair[1]/pair[0]))
        take("after")
    require(next(it, None) is None and len(shape) == 1, "extra rows or dispatch drift")
    return mixed, controls, next(iter(shape))


def metrics(rows):
    times = [r["ns"] for r in rows]
    return dict(n=len(times), median=median(times), maximum=max(times),
                over100=sum(t > 100_000_000 for t in times))


def by_arm(rows):
    return {a: metrics([r for r in rows if r["arm"] == a]) for a in sorted({r["arm"] for r in rows})}


def diagnostic(rows):
    steps = [r["detail"] for r in rows if r["arm"] == "D"]
    return {k: mean(s[k] for s in steps) for k in steps[0]}


def imbalance(mixed):
    # All measured dispatches have exactly four jobs. This is a job average,
    # not a measure of which physical core or OS thread took the longest.
    def gap(rows):
        d = diagnostic(rows)
        last = d["GateCPU"] + d["OtherCPU"]
        avg = d["AllCPU"]/4
        return dict(step=d["Step"], last_cpu=last, average_job_cpu=avg, gap=last-avg,
                    residual=d["GateResidual"] + d["OtherResidual"])

    sets = {s: gap([r for r in mixed if r["launch"] == s]) for s in SETS}
    final = [r for r in mixed if r["launch"] == SETS[-1]]
    groups = {str(i): gap([r for r in final if r["group"] == i])
              for i in sorted({r["group"] for r in final})}
    return dict(sets=sets, final_groups=groups)


def slowest_contrast(mixed):
    # Exploratory. Use the other six steps of the same replay as the reference.
    worst = max((r for r in mixed if r["arm"] == "D"), key=lambda r: r["ns"])
    peers = [r for r in mixed if r["launch"] == worst["launch"] and
             r["group"] == worst["group"] and r["arm"] == "D" and r is not worst]
    require(len(peers) == 6, "wrong replay")
    return {k: worst["detail"][k] - value for k, value in diagnostic(peers).items()}


def report(rows):
    mixed, controls, shape = decode(rows)
    halves = [[r for r in mixed if r["half"] == i] for i in (0, 1)]
    stats = [by_arm(h) for h in halves]
    ratios = {a: stats[1][a]["median"]/stats[0][a]["median"] for a in "BHSD"}
    directions = {d: [by_arm([r for r in h if r["direction"] == d]) for h in halves] for d in "BD"}

    def both(arm):
        return all(first[arm]["median"] < second[arm]["median"] for first, second in directions.values())

    broad = all(ratios[a] >= 1.15 for a in "BHS") and both("B")
    tracking = ratios["D"] >= 1.15 and both("D")
    early, late = map(diagnostic, halves)
    delta = {k: late[k] - early[k] for k in early}
    components = {k: delta["Gate"+k] + delta["Other"+k] for k in PARTS}
    components["Outside"] = delta["Outside"]
    require(abs(sum(components.values()) - delta["Step"]) < 0.01, "accounting error")
    contributors = []
    if broad and tracking and delta["Step"] > 0:
        contributors = [k for k, value in components.items() if value > delta["Step"]/2]
    require(shape[1] == 4*shape[0], "expected four jobs per dispatch")
    return dict(exploratory_imbalance=imbalance(mixed), halves=stats, ratios=ratios, broad=broad, tracking=tracking, contributors=contributors,
                launch_directions=directions, controls=controls,
                sets={s: by_arm([r for r in mixed if r["launch"] == s]) for s in SETS},
                set_means={s: diagnostic([r for r in mixed if r["launch"] == s]) for s in SETS},
                positions=[by_arm([r for r in mixed if r["pos"] == i]) for i in range(3)],
                slowest={a: max((r for r in mixed if r["arm"] == a), key=lambda r: r["ns"]) for a in "BHSD"},
                exploratory_slowest_minus_six=slowest_contrast(mixed),
                other_calls_jobs=list(shape), early_mean=early, late_mean=late, delta=delta,
                components=components, replay_count=sum(r["event"] == "decode" for r in rows),
                min_free=min(r["memory"]["free_percent"] for r in rows), swapouts=rows[0]["initial"]["swapouts"])


def score(folder=HERE):
    d = load(folder, "D.json")
    base = load(PARENT, "B.json")
    require(all(d[k] == base[k] for k in ("go", "revision", "sources", "fixture_sha256")), "wrong base")
    require(d["diagnostic"] == load(HERE, "D.json")["diagnostic"] and
            d["diagnostic"]["critical_path.go"] == probe.sha(HERE/"path.go.txt"), "wrong diagnostic")
    journal = folder/"ac.jsonl"
    return dict(report(list(map(json.loads, journal.read_bytes().splitlines()))),
                journal=probe.sha(journal), binary=d["binary_sha256"],
                sources={n: probe.sha(HERE/n) for n in ("protocol.md", "build.py", "panel.py", "path.go.txt")})


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
