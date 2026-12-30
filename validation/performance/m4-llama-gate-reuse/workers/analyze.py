# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from collections import Counter
from itertools import pairwise
from pathlib import Path
from statistics import median
import sys

if __package__:
    from .worker_panel import AC, HERE, PANELS, PARENT, SIG, check, load, probe, require
else:
    from worker_panel import AC, HERE, PANELS, PARENT, SIG, check, load, probe, require


def read(folder, panel):
    rows = list(map(json.loads, (folder/(panel+".jsonl")).read_bytes().splitlines()))
    initial = rows[0]["initial"]
    expected = AC if panel == "trace" else rows[0]["power"]
    last = 0
    it = iter(rows)
    groups = {}

    def take(event):
        nonlocal last
        row = next(it, None)
        require(row and row["event"] == event and row["name"] == name, "schedule drift")
        require(row["offset"] > last, "clock reversal")
        last = row["offset"]
        check(row, initial, expected)
        return row

    for name, orders in PANELS[panel].items():
        require(take("before")["initial"] == initial, "guard drift")
        take("ready")
        groups[name] = []
        for i, order in enumerate(orders):
            for arm in order:
                r = take("decode")
                require(r["pair"] == i and r["arm"] == arm, "order drift")
                sample = r["sample"]
                require(sample["signature"] == SIG, "output drift")
                require(len(sample["ns"]) == 7 and all(type(n) is int and n > 0 for n in sample["ns"]), "duration")
                require(("Trace" in sample) == (arm == "W"), "mixed clocks")
                require(("Counts" in sample) == (arm == "V"), "counter drift")
                if arm == "V":
                    require(len(sample["Counts"]) == 7 and
                            all(n == 28 and 0 <= m < n for n,m in sample["Counts"]), "invalid layers")
                if arm == "W":
                    require(len(sample["Trace"]) == 7, "missing trace")
                    for t, n in zip(sample["Trace"], sample["ns"]):
                        validate(t, n)
                if i:
                    groups[name].append(r)
        take("after")
    require(next(it, None) is None, "extra samples")
    return groups, dict(power=expected, replays=sum(r["event"] == "decode" for r in rows),
                        swapouts=initial["swapouts"], minimum_free=min(r["memory"]["free_percent"] for r in rows),
                        sha256=probe.sha(folder/(panel+".jsonl")))


def validate(t, ns):
    totals = [[0]*4 for _ in range(4)]
    require(len(t["Layers"]) == 28, "layer count")
    for layer in t["Layers"]:
        require(len(layer) == 4, "range count")
        for w, cpu, wall, end in layer:
            require(0 <= w < 4 and 0 < cpu and 0 < wall <= end <= ns, "invalid worker timing")
            totals[w][0] += 1
            totals[w][1] += cpu
            totals[w][2] += wall
        totals[max(layer, key=lambda j:j[3])[0]][3] += 1
    require(totals == t["Gate"]["Worker"], "worker mismatch")
    elapsed = 0
    for k, count in (("Gate", 28), ("Other", 169)):
        a = t[k]
        require(len(a["Worker"]) == 4 and a["Calls"] == count and a["Jobs"] == count*4, "coverage")
        require(all(0 <= last <= jobs and cpu >= 0 and wall >= 0 for jobs,cpu,wall,last in a["Worker"]), "counters")
        jobs, cpu, _, last = map(sum, zip(*a["Worker"]))
        require(jobs == a["Jobs"] and cpu == a["AllCPU"] and last == count, "totals")
        elapsed += sum(a[v] for v in ("Start","CPU","Residual","Join"))
    require(0 < elapsed <= ns, "elapsed")


def stats(steps):
    if not steps:
        return dict(steps=0)
    last, ranges, heaviest = (Counter() for _ in range(3))
    repeats = [0, 0, 0]
    for ns, t in steps:
        winners = []
        for layer in t["Layers"]:
            k = max(range(4), key=lambda i:layer[i][3])
            w = layer[k][0]
            c = max(layer, key=lambda j:j[1])[0]
            last[w] += 1
            ranges[k] += 1
            heaviest[c] += 1
            winners.append((w,k,c))
        for prev, cur in pairwise(winners):
            for i in range(3):
                repeats[i] += int(prev[i] == cur[i])
    out = dict(steps=len(steps), median_ns=median(n for n,_ in steps),
               concentrated=sum(max(r[3] for r in t["Gate"]["Worker"]) >= 14 for _,t in steps),
               worker_last=[last[i] for i in range(4)], range_last=[ranges[i] for i in range(4)],
               cpu_heaviest=[heaviest[i] for i in range(4)], adjacent_pairs=27*len(steps),
               same_worker=repeats[0], same_range=repeats[1], same_heaviest=repeats[2])
    out["ranges"] = []
    for i in range(4):
        jobs = [layer[i] for _,t in steps for layer in t["Layers"]]
        out["ranges"].append(dict(cpu_per_job=sum(j[1] for j in jobs)/len(jobs),
                                  wall_per_job=sum(j[2] for j in jobs)/len(jobs),
                                  start_per_job=sum(j[3]-j[2] for j in jobs)/len(jobs)))
    for k in ("Gate", "Other"):
        out[k] = []
        for w in range(4):
            jobs,cpu,wall,count = map(sum, zip(*(t[k]["Worker"][w] for _,t in steps)))
            out[k].append(dict(jobs=jobs, last=count, cpu_per_job=cpu/jobs if jobs else None,
                               wall_per_job=wall/jobs if jobs else None))
    return out


def samples(rows):
    return [(n,t) for r in rows for n,t in zip(r["sample"]["ns"],r["sample"]["Trace"])]


def profile(folder):
    groups, env = read(folder, "trace")
    out = {}
    for name, rows in groups.items():
        data = samples(rows)
        out[name] = dict(all=stats(data), slow=stats([p for p in data if p[0]>100_000_000]),
                         normal=stats([p for p in data if p[0]<=100_000_000]))
    return dict(sets=out, environment=env)


def comparison(groups):
    from hybrid.replay import summarize
    triplets, controls = [], []
    prior = str.maketrans("BEU", "BCH")
    current = str.maketrans("BCH", "BEU")
    for name, rows in groups.items():
        for i, order in enumerate(PANELS["trial"][name][1:], 1):
            ns = [r["sample"]["ns"] for r in rows if r["pair"] == i]
            if len(order) == 2:
                controls.append(dict(name=name, order=order, ratio=sum(ns[1])/sum(ns[0])))
            else:
                mapped = order.translate(prior)
                triplets.append((name, mapped, dict(zip(mapped, ns))))
    out = summarize(triplets, controls)
    for k in ("arms", "comparisons"):
        out[k] = {a.translate(current): s for a,s in out[k].items()}
    for ref in out["comparisons"].values():
        for m in ref["metrics"].values():
            m["strata"] = {k.replace("H_", "U_"):v for k,v in m["strata"].items()}
    return out


def stability(rows, power):
    require(rows and rows[-1]["power"] == power and rows[-1]["mode"] == 0, "unstable restart")
    elapsed = rows[-1]["offset"]
    for i in range(len(rows)-1, -1, -1):
        r = rows[i]
        require(r["power"] == power and r["mode"] == 0, "unstable source or power mode")
        if elapsed - r["offset"] >= 30:
            return elapsed - r["offset"]
    raise ValueError("short power preflight")


def score(folder=HERE):
    base = load(PARENT, "B.json")
    builds = {arm: load(folder, arm+".json") for arm in "WEUV"}
    require(len({m["binary_sha256"] for m in [base,*builds.values()]}) == 5, "duplicate build")
    for arm, record in builds.items():
        require(all(record[k] == base[k] for k in ("go","revision","fixture_sha256","sources")), "build drift")
        require((record["fixture_files"] == base["fixture_files"]) == (arm in "EU"), "fixture drift")
        if arm != "W":
            d = record["diagnostic"]
            require(d["arm"] == arm and d["files"]["slot_plan.go"] == probe.sha(HERE/"plan.go.txt"), "wrong plan")
    trial, guard = read(folder, "trial")
    if folder == HERE:
        rows = list(map(json.loads, (folder/"stability.jsonl").read_bytes().splitlines()))
        guard["stable_seconds"] = stability(rows,guard["power"])
    witness, env = read(folder, "witness")
    counts = [p for r in witness["counts"] for p in r["sample"]["Counts"]]
    require(len(counts) == 42 and all(n == 28 and 0 <= moved < 28 for n,moved in counts), "invalid counts")
    require(env["power"] == guard["power"], "witness power drift")
    result = comparison(trial)
    result["timing_criteria_met"] = result["advance"]
    result["advance"] = result["advance"] and guard["power"] == AC
    return dict(trace=profile(folder), trial=result, trial_environment=guard,
                witness=dict(environment=env, calls=sum(n for n,m in counts),
                             unequal=sum(m for n,m in counts), active_steps=sum(m>0 for n,m in counts)),
                sources={f:probe.sha(HERE/f) for f in ("protocol.md","split.md","recovery.md","stable.md","worker_panel.py",
                                                       "diagnostic.py","uneven.py","plan.go.txt")})


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
