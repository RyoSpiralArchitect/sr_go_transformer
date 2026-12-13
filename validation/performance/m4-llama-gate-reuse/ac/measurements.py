# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay ordinary AC panels separately from locked-thread CPU observations."""
import json
from statistics import median

if __package__:
    from .experiment import HERE, SCHEDULE
else:
    from experiment import HERE, SCHEDULE
from tail.panel import PARENT, SIG, load, phase, probe, require
from tail.score import ordinary


def validate_worker(st, fixed):
    for key in ("CPU", "Wall", "Tiles", "Jobs"):
        values = st[key]
        require(len(values) == 4 and all(type(v) is int and v >= 0 for v in values), "worker counters")
    require(st["Calls"] == 28 and sum(st["Jobs"]) == 112 and sum(st["Tiles"]) == 28*256,
            "Gate/Up coverage")
    for tiles, jobs, cpu, wall in zip(st["Tiles"], st["Jobs"], st["CPU"], st["Wall"]):
        require(tiles % 8 == 0 and tiles >= jobs * 8 and (jobs > 0 or tiles == cpu == wall == 0),
                "invalid tile assignment")
        if fixed:
            require(tiles == jobs * 64, "fixed assignment changed")
    for k in ("CPU", "Wall"):
        require(0 < st["Last"+k] <= sum(st[k]), "invalid critical callback clock")


def read(folder, name):
    orders = SCHEDULE[name]
    initial = load(folder, name+"-memory.json")
    phase.fixed.check_memory(initial, initial)
    data = list(map(json.loads, (folder/(name+".jsonl")).read_bytes().splitlines()))
    require([(r["pair"], r["arm"]) for r in data] ==
            [(i, arm) for i, order in enumerate(orders) for arm in order], "schedule drift")
    for row in data:
        phase.fixed.check_memory(row["memory"], initial)
        s = row["sample"]
        require(s["signature"] == SIG, "output drift")
        require(len(s["ns"]) == 7 and all(type(t) is int and t > 0 for t in s["ns"]), "bad times")
        if name == "cpu":
            require(len(s["Workers"]) == 7, "step count")
            for ns, st in zip(s["ns"], s["Workers"]):
                validate_worker(st, row["arm"] == "X")
                require(st["LastWall"] <= ns, "clock outside step")
        else:
            require("Workers" not in s and "Stats" not in s, "instrumented timing")
    return [r for r in data if r["pair"]]


def sharing(rows):
    # Reuse the earlier paired-ratio arithmetic with B as reference and C as candidate.
    to_ab = str.maketrans("BC", "AB")
    to_bc = str.maketrans("AB", "BC")
    result = ordinary([dict(row, arm=row["arm"].translate(to_ab)) for row in rows])
    for key in ("total", "typical", "maximum"):
        ratios = result[key]["by_order"]
        result[key]["by_order"] = {k.translate(to_bc): v for k, v in ratios.items()}
    for pair in result["same"]:
        pair["order"] = pair["order"].translate(to_bc)
    result["C"] = result.pop("B")
    result["B"] = result.pop("A")
    total = result["total"]
    result["advance"] = (total["ratio"] <= .98 and total["wins"] >= 12 and
                         max(total["by_order"].values()) < 1 and result["maximum"]["ratio"] <= 1 and
                         result["C"]["over100"] <= result["B"]["over100"])
    return result


def cpu(rows, arm):
    samples = [r["sample"] for r in rows if r["arm"] == arm]
    comparisons = []
    for i, sample in enumerate(samples, 1):
        times, steps = sample["ns"], sample["Workers"]
        hi, mid = times.index(max(times)), times.index(median(times))
        cpu_ns = steps[hi]["LastCPU"] - steps[mid]["LastCPU"]
        wall = steps[hi]["LastWall"] - steps[mid]["LastWall"]
        comparisons.append(dict(replay=i, peak=hi+1, middle=mid+1, step_ns=times[hi]-times[mid],
                                gate_wall_ns=wall, gate_cpu_ns=cpu_ns, residual_ns=wall-cpu_ns))
    all_steps = [step for s in samples for step in s["Workers"]]
    totals = {k: [sum(st[k][i] for st in all_steps) for i in range(4)]
              for k in ("CPU", "Wall", "Tiles", "Jobs")}
    return dict(comparisons=comparisons, totals=totals,
                critical_cpu_fraction=sum(st["LastCPU"] for st in all_steps)/sum(st["LastWall"] for st in all_steps),
                unequal_steps=sum(max(st["Tiles"]) != min(st["Tiles"]) for st in all_steps),
                over100=sum(ns > 100_000_000 for s in samples for ns in s["ns"]),
                medians={key: median(r[key] for r in comparisons)
                         for key in ("step_ns", "gate_wall_ns", "gate_cpu_ns", "residual_ns")})


def score(folder=HERE):
    base = load(PARENT, "B.json")
    binaries = {base["binary_sha256"], load(PARENT, "A.json")["binary_sha256"]}
    for arm in ("C", "X", "Y"):
        record = load(folder, arm+".json")
        require(all(record[k] == base[k] for k in ("revision", "sources", "go", "fixture_sha256")),
                "wrong sources")
        require(record["binary_sha256"] not in binaries, "duplicate build")
        binaries.add(record["binary_sha256"])
        overlay = record["diagnostic"]
        require(overlay["arm"] == arm and overlay["dynamic"] == (arm != "X") and
                overlay["thread_clocks"] == (arm != "C"), "wrong arm")
        if arm != "C":
            for path, source in (("thread_clock.go", "cpu.go.txt"), ("clock.go", "clock.go.txt")):
                require(overlay["files"][path] == probe.sha(HERE/source), "clock source changed")
    for name in SCHEDULE:
        for point in ("before", "after"):
            require((folder/f"{name}-{point}").read_text().splitlines()[0] == "Now drawing from 'AC Power'",
                    "power changed")
    data = read(folder, "cpu")
    return dict(ordinary=ordinary(read(folder, "ordinary")), sharing=sharing(read(folder, "sharing")),
                cpu={arm: cpu(data, arm) for arm in "XY"},
                sources={name: probe.sha(HERE/name) for name in
                         ("protocol.md", "experiment.py", "share.go.txt", "clock.go.txt", "cpu.go.txt")},
                journals={name: probe.sha(folder/(name+".jsonl")) for name in SCHEDULE})


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
