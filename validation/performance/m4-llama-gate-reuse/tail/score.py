# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the frozen crossover and attribute step time in the diagnostic only."""
import json
from statistics import median

if __package__:
    from .panel import HERE, PANELS, PARENT, SIG, load, phase, probe, require
else:
    from panel import HERE, PANELS, PARENT, SIG, load, phase, probe, require

LIMIT = 100_000_000


def read(folder, name):
    initial = load(folder, name+"-memory.json")
    phase.fixed.check_memory(initial, initial)
    rows = list(map(json.loads, (folder/(name+".jsonl")).read_bytes().splitlines()))
    expected = [(i, arm) for i, order in enumerate(PANELS[name]) for arm in order]
    require([(r["pair"], r["arm"]) for r in rows] == expected, "wrong schedule")
    for row in rows:
        phase.fixed.check_memory(row["memory"], initial)
        s = row["sample"]
        require(s["signature"] == SIG, "output drift")
        require(len(s["ns"]) == 7 and all(type(n) is int and n > 0 for n in s["ns"]), "bad times")
        if name == "diagnostic":
            require(len(s["Stats"]) == 7 and min(s["Noop"], s["Stream"]) > 0, "missing clocks")
            for ns, st in zip(s["ns"], s["Stats"]):
                require(st["Gate"]["Calls"] == 28 and st["All"]["Calls"] == 197, "dispatch count")
                for key in ("Gate", "All"):
                    clocks = st[key]
                    require(all(type(n) is int and n >= 0 for n in clocks.values()) and
                            clocks["UntilStart"] + clocks["Body"] + clocks["Return"] <= ns
                            and clocks["FirstStart"] <= clocks["UntilStart"]
                            and clocks["Body"] <= clocks["Longest"], "invalid interval")
        else:
            require("Stats" not in s, "mixed panels")
    return [r for r in rows if r["pair"]]


def ordinary(rows):
    times = {"A": [], "B": []}
    ratios = {key: {"AB": [], "BA": []} for key in ("total", "typical", "maximum")}
    same = []
    for x, y in zip(rows[::2], rows[1::2]):
        order = x["arm"] + y["arm"]
        left, right = x["sample"]["ns"], y["sample"]["ns"]
        if order in ("AA", "BB"):
            same.append(dict(pair=x["pair"], order=order, ratio=sum(right)/sum(left)))
            continue
        a, b = (left, right) if order == "AB" else (right, left)
        times["A"].append(a)
        times["B"].append(b)
        for key, fn in (("total", sum), ("typical", median), ("maximum", max)):
            ratios[key][order].append(fn(b)/fn(a))
    out = {"same": same}
    for key, groups in ratios.items():
        pool = groups["AB"] + groups["BA"]
        out[key] = dict(ratio=median(pool), wins=sum(v < 1 for v in pool),
                        by_order={o: median(v) for o, v in groups.items()})
    typical = out["typical"]
    out["repeat"] = typical["wins"] >= 12 and max(typical["by_order"].values()) < 1
    for arm, samples in times.items():
        out[arm] = dict(steps=sum(map(len, samples)), over100=sum(t > LIMIT for ns in samples for t in ns),
                        isolated=sum(100*t > 115*median(ns) for ns in samples for t in ns))
    return out


def components(s, i):
    st, ns = s["Stats"][i], s["ns"][i]
    all_jobs = st["All"]
    return dict(ns=ns, start=all_jobs["UntilStart"], body=all_jobs["Body"], finish=all_jobs["Return"],
                outside=ns-sum(all_jobs[k] for k in ("UntilStart", "Body", "Return")),
                gate_body=st["Gate"]["Body"], spread=all_jobs["Spread"], mean=all_jobs["Mean"],
                max_join=all_jobs["MaxJoin"], cpu_per_wall=st["CPU"]/ns, involuntary=st["Involuntary"],
                gc=st["GC"], faults=st["Faults"])


def diagnostic(rows):
    comparisons = []
    controls = {}
    for row in rows:
        s = row["sample"]
        ns = s["ns"]
        hi, mid = ns.index(max(ns)), ns.index(median(ns))
        peak, typical = components(s, hi), components(s, mid)
        comparisons.append(dict(pair=row["pair"], peak_step=hi+1, median_step=mid+1,
                                delta={k: peak[k]-typical[k] for k in peak}))
    for key, over in (("over", True), ("rest", False)):
        samples = [r["sample"] for r in rows if (max(r["sample"]["ns"]) > LIMIT) == over]
        controls[key] = dict(count=len(samples), **{
            field: median(s[field] for s in samples) if samples else None for field in ("Noop", "Stream")})
    events = [dict(pair=r["pair"], step=i+1, values=components(r["sample"], i))
              for r in rows for i, ns in enumerate(r["sample"]["ns"]) if ns > LIMIT]
    return dict(comparisons=comparisons, controls=controls, over100=events)


def score(folder=HERE):
    diag, base = load(folder, "D.json"), load(PARENT, "B.json")
    require(all(diag[k] == base[k] for k in ("revision", "sources", "go", "fixture_sha256"))
            and diag["binary_sha256"] != base["binary_sha256"], "diagnostic build mismatch")
    require(diag["diagnostic"]["fixed_clock_test.go"] == probe.sha(HERE/"probe.go.txt"), "probe drift")
    return dict(ordinary=ordinary(read(folder, "ordinary")), diagnostic=diagnostic(read(folder, "diagnostic")),
                journals={name: probe.sha(folder/(name+".jsonl")) for name in PANELS})


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
