# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the workload and distinguish service time, CPU cost and scheduling."""

from collections import Counter
import gzip
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys

if __package__:
    from . import collect, restart
else:
    import collect
    import restart
from order.channels.score_channels import compare, distribution, ordinary
from order.caller import evaluate
from order.panel import check, END, load, probe, require
from workers.worker_panel import BATTERY

HERE = collect.HERE
CONTRASTS = ("WA", "CA", "BA", "BC", "BW")


def components(s):
    user, system = map(sum, zip(*s["CPU"]))
    return dict(user=user, system=system, cpu=user + system)


def quantities(s, mode):
    if mode == "T":
        ns = s["ns"]
        return dict(typical=median(ns), total=sum(ns), maximum=max(ns), cpu=components(s)["cpu"])
    return {
        part + "_" + metric: sum(step[part][metric] for step in s["Trace"])
        for part in collect.PARTS
        for metric in ("LongestNS", "JoinNS")
    }


def by_arm(samples, mode):
    if mode == "T":
        stats = ordinary(samples)
        wall = sum(sum(s["ns"]) for s in samples)
        for k in ("user", "system", "cpu"):
            totals = [components(s)[k] for s in samples]
            stats[k + "_ns"] = sum(totals)
            stats["median_" + k + "_ns"] = median(totals)
        stats["wall_ns"] = wall
        stats["busy_cores"] = stats["cpu_ns"] / wall
        return stats
    steps = [step for s in samples for step in s["Trace"]]
    result = {}
    for part in collect.PARTS:
        totals = {k: sum(step[part][k] for step in steps) for k in steps[0][part]}
        totals["mean_longest_ns"] = totals["LongestNS"] / totals["Calls"]
        totals["mean_phase_ns_per_step"] = totals["JoinNS"] / len(steps)
        result[part] = totals
    attempts = sum(result[p]["Attempts"] for p in collect.PARTS)
    hits = sum(result[p]["Hits"] for p in collect.PARTS)
    return dict(
        phases=result,
        steps=len(steps),
        hits=hits,
        attempts=attempts,
        hit_rate=hits / attempts if attempts else None,
    )


def summarize(rows, mode):
    groups, controls, passes = [], [], {}
    per_arm = {a: [] for a in collect.ARMS}
    for batch in (1, 2):
        tag = mode + str(batch)
        samples = {a: [] for a in collect.ARMS}
        for index in range(1, 13):
            group, control = {}, []
            for row in rows[tag]:
                if row["pair"] != index:
                    continue
                a, s = row["arm"], row["sample"]
                if row["kind"] == "mixed":
                    group[a] = quantities(s, mode)
                    samples[a].append(s)
                    per_arm[a].append(s)
                elif row["kind"] == "control":
                    control.append((a, s))
            if control:
                (a, x), (b, y) = control
                require(a == b, "control drift")
                controls.append(
                    dict(
                        tag=tag,
                        arm=a,
                        total=sum(y["ns"]) / sum(x["ns"]),
                        cpu=components(y)["cpu"] / components(x)["cpu"],
                    )
                )
            groups.append((batch, group))
        passes[tag] = {a: by_arm(s, mode) for a, s in samples.items()}
    require(sorted(tuple(g) for _, g in groups) == sorted(permutations(collect.ARMS)), "quartets")
    require(Counter(c["arm"] for c in controls) == dict.fromkeys(collect.ARMS, 2), "controls")
    return dict(
        arms={a: by_arm(s, mode) for a, s in per_arm.items()},
        comparisons={c: compare(groups, c, "ratios") for c in CONTRASTS},
        passes=passes,
        controls=controls,
    )


def trace_guards(rows, study=collect):
    stream = iter(rows)
    before = next(stream)
    require(
        before["event"] == "before" and before["binary"] == load(study.HERE, "T.json")["binary_sha256"],
        "wrong T",
    )
    initial = before["initial"]
    check(before, initial, collect.settle.AC)
    low = before["memory"]["free_percent"]
    last = before["offset"]

    def take(event):
        nonlocal last, initial, low
        r = next(stream, None)
        require(r and r["event"] == event and r["offset"] > last, "incomplete trace replay")
        last = r["offset"]
        low = min(low, r["memory"]["free_percent"])
        if event == "ready":
            require(r["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
            initial = r["memory"]
        check(r, initial, collect.settle.AC)
        return r

    while last - before["offset"] < 30_000_000_000:
        take("hold")
    take("load")
    ready = take("ready")
    require(ready["loaded"] == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "bad parent")
    while last - ready["offset"] < 10_000_000_000:
        take("hold")
    for group, arm in study.trace_sequence():
        row = take("sample")
        require((row["batch"], row["arm"]) == (group, arm), "trace schedule")
        study.validate("T", arm, "I", row["sample"])
    end = take("after")
    require(end["parent"] == END["endpoint"] and next(stream, None) is None, "trace parent or trailing data")
    return dict(
        trace_sha256=end["trace_sha256"],
        minimum_free=low,
        power=before["power"],
        initial_swapouts=before["initial"]["swapouts"],
        final_swapouts=initial["swapouts"],
    )


def validate_events(row, study=collect):
    arm, events = row["arm"], row["events"]
    slots = [0] * 4
    require(arm in tuple(study.ARMS), "wake route")
    require(0 < len(events) <= sum(study.calls(arm).values()) * 4 * 7, "wakeup count")
    for slot, phase, delay, same, active in events:
        require(type(slot) is int and 0 <= slot < 4 and type(delay) is int and delay >= 0, "wake event")
        require(phase in ("gate", "chain", "other") and (phase != "chain" or arm in "CBF"), "wake phase")
        require(same in (0, 1) and type(active) is int and -1 <= active <= delay, "Go P transition")
        slots[slot] += 1
    require(len(row["closed"]) == 4 and all(c in (0, 1) for c in row["closed"]), "bad shutdown")
    require(row["waits"] == [a + b for a, b in zip(slots, row["closed"])], "unmatched receives")
    phases = Counter(x[1] for x in events)
    require(phases["gate"] <= 28 * 7 * 4 and phases["chain"] <= 28 * 7 * 4, "inconsistent phase counts")
    require(bool(phases["gate"]) == (arm != "M"), "gate phase mismatch")
    require(bool(phases["chain"]) == (arm in "CBF"), "chain phase missing")


def wakeups(folder, study=collect):
    collect.stable(folder)
    with (folder / "trace-run.jsonl").open() as f:
        env = trace_guards(map(json.loads, f), study)
    with gzip.open(folder / "wakeups.jsonl.gz") as f:
        rows = list(map(json.loads, f))
    require([(r["batch"], r["arm"]) for r in rows] == list(study.trace_sequence()), "cohort order")
    for r in rows:
        validate_events(r, study)
    result = {}
    for a in study.ARMS:
        groups = [r["events"] for r in rows if r["batch"] and r["arm"] == a]
        events = [e for group in groups for e in group]
        steps = 7 * len(groups)
        result[a] = dict(
            steps=steps,
            jobs=sum(study.calls(a).values()) * 4 * steps,
            wakes=len(events),
            wakes_per_step=len(events) / steps,
            by_pass=[len(g) for g in groups],
            activation=sum(e[4] >= 0 for e in events),
            same_p=sum(e[3] for e in events),
            delay=distribution(e[2] for e in events),
            phases=dict(Counter(e[1] for e in events)),
        )
    return dict(environment=env, arms=result)


def screen(metrics, wakes, over100):
    def improves(name, threshold):
        v = metrics[name]
        return v["ratio"] <= threshold and v["wins"] >= 16 and max(v["strata"].values()) < 1

    required = dict(
        wakes=wakes <= 0.9,
        cpu=metrics["cpu"]["ratio"] <= 1.01,
        typical=metrics["typical"]["ratio"] <= 1.01,
        outliers=over100 <= 0,
    )
    faster = improves("total", 0.99) and metrics["maximum"]["ratio"] <= 1.01
    tail = improves("maximum", 0.98) and metrics["total"]["ratio"] <= 1.01
    return dict(
        required=required, faster=faster, tail=tail, passed=all(required.values()) and (faster or tail)
    )


class GuardedJournal:
    """Replay timestamps, power and memory independently of the live collector."""

    def __init__(self, rows):
        self.stream = iter(rows)
        first = next(self.stream)
        require(first["event"] == "before", "missing preflight")
        self.initial = first["initial"]
        check(first, self.initial, collect.settle.AC)
        self.last = first["offset"]
        self.env = dict(
            power=first["power"],
            minimum_free=first["memory"]["free_percent"],
            initial_swapouts=self.initial["swapouts"],
            loading_swapouts={},
        )

    def take(self, event, **expected):
        row = next(self.stream, None)
        require(
            row and row["event"] == event and row["offset"] > self.last,
            "incomplete sequence or time reversal",
        )
        require(all(row.get(k) == v for k, v in expected.items()), "schedule or receipt drift")
        self.last = row["offset"]
        self.env["minimum_free"] = min(self.env["minimum_free"], row["memory"]["free_percent"])
        if event == "ready":
            change = row["memory"]["swapouts"] - self.initial["swapouts"]
            require(change >= 0, "counter reversal")
            self.env["loading_swapouts"][row["mode"]] = change
            self.initial = row["memory"]
        check(row, self.initial, collect.settle.AC)
        if event == "rest":
            require(row["memory"]["free_percent"] >= 43, "rest headroom")
        return row

    def hold(self, seconds, event="hold"):
        start = self.last
        while self.last - start < seconds * 1_000_000_000:
            self.take(event)

    def finish(self):
        require(next(self.stream, None) is None, "trailing records")
        self.env["final_swapouts"] = self.initial["swapouts"]
        return self.env


def paired_series(stream):
    reader = GuardedJournal(stream)
    reader.hold(30)
    rows = {}
    for mode in "TG":
        if mode == "G":
            reader.take("rest")
            reader.hold(60, "rest")
        reader.take("load", mode=mode, binary=load(HERE, mode + ".json")["binary_sha256"])
        reader.take("ready", mode=mode, loaded=dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]))
        reader.hold(10)
        for tag in (mode + "1", mode + "2"):
            rows[tag] = []
            for kind, i, arm, key in collect.schedule(tag):
                row = reader.take("sample", run=tag, kind=kind, pair=i, arm=arm, key=key)
                collect.validate(mode, arm, key, row["sample"])
                rows[tag].append(row)
            reader.take("verified", run=tag, parent=END["endpoint"])
        reader.take("after", mode=mode)
    return rows, dict(reader.finish(), replays=sum(map(len, rows.values())))


def read_series(folder):
    collect.stable(folder)
    window = [json.loads(line) for line in (folder / "settle.jsonl").read_text().splitlines()][-13:]
    require(restart.ready(window), "restart preflight")
    path, opener = evaluate.journal(folder)
    with opener(path, "rb") as f:
        rows, env = paired_series(map(json.loads, f))
    require(env["replays"] == 240 and env["power"] == collect.settle.AC, "sequence drift")
    workspaces = {r["sample"]["workspace_bytes"] for series in rows.values() for r in series}
    require(len(workspaces) == 1, "workspace changed")
    result = dict(
        environment=env,
        workspace_bytes=workspaces.pop(),
        ordinary=summarize(rows, "T"),
        diagnostic=summarize(rows, "G"),
        journal=probe.sha(path),
    )
    return result


def interrupted(folder, expected):
    """Audit the original stop independently. These records never enter a comparison."""
    collect.stable(folder)
    path, opener = evaluate.journal(folder)
    with opener(path, "rb") as f:
        rows = list(map(json.loads, f))
    require(
        [(r["event"], r["run"]) for r in rows[-3:]] == [("load", "T2"), ("ready", "T2"), ("stable", "T2")],
        "unrecognized stop",
    )
    seen = Counter(r["run"] for r in rows if r["event"] == "sample")
    require(seen == {"G1": 60, "T1": 60}, "incomplete first pass")
    for r in rows[:-1]:
        require(
            r["memory"]["swapouts"] == (expected[1] if r is rows[-2] else expected[0]),
            "unexpected earlier swap",
        )
    try:
        evaluate.read(rows, sequence=collect.schedule, verify=collect.validate)
    except ValueError as exc:
        require(str(exc) == "memory guard", "different stop")
    else:
        raise ValueError("missing stop")
    swap = [r["memory"]["swapouts"] for r in rows[-3:]]
    require(swap == expected, "wrong swap stop")
    return dict(
        excluded=dict(seen),
        swapouts=swap,
        journal=probe.sha(path),
        preflight=probe.sha(folder / "settle.jsonl"),
    )


def power_stop(folder):
    """Keep the AC loss separate even though the entire T schedule had completed."""
    collect.stable(folder)
    window = [json.loads(line) for line in (folder / "settle.jsonl").read_text().splitlines()][-13:]
    require(restart.ready(window), "restart preflight")
    path, opener = evaluate.journal(folder)
    with opener(path, "rb") as f:
        rows = list(map(json.loads, f))
    seen = Counter(r["run"] for r in rows if r["event"] == "sample")
    require(seen == {"T1": 60, "T2": 60, "G1": 60, "G2": 47}, "unexpected power stop")
    end = rows[-1]
    require(
        end["event"] == "sample"
        and end["run"] == "G2"
        and end["power"] == BATTERY
        and all(r["power"] == collect.settle.AC for r in rows[:-1])
        and all(r["low_power"] == 0 and r["memory"]["swapouts"] == 36380 for r in rows),
        "power or memory stop changed",
    )
    try:
        paired_series(rows)
    except ValueError as exc:
        require(str(exc) == "power drift", "different stop")
    else:
        raise ValueError("missing power stop")
    return dict(
        excluded=dict(seen),
        power=end["power"],
        swapouts=end["memory"]["swapouts"],
        journal=probe.sha(path),
        preflight=probe.sha(folder / "settle.jsonl"),
    )


def score(folder=HERE):
    base = load(HERE.parents[1], "B.json")
    binaries = {}
    for mode in "GT":
        ref = load(HERE, mode + ".json")
        require(all(ref[k] == base[k] for k in ("revision", "go", "fixture_sha256", "sources")), "base drift")
        diagnostic = ref["diagnostic"]
        require(
            diagnostic["mode"] == mode and ("handoff.go" in diagnostic["files"]) == (mode == "G"),
            "wrong build",
        )
        binaries[mode] = ref["binary_sha256"]
    require(binaries["G"] != binaries["T"], "duplicate executables")
    result = read_series(folder)
    result["interrupted"] = [
        interrupted(HERE / "interrupted", [0, 16, 17020]),
        interrupted(HERE / "interrupted-2", [17020, 34056, 36380]),
        power_stop(HERE / "interrupted-3"),
    ]
    result["runtime"] = wakeups(folder / "trace")
    t, trace = result["ordinary"], result["runtime"]["arms"]
    result["screen"] = {
        a: screen(
            t["comparisons"][a + "A"],
            trace[a]["wakes_per_step"] / trace["A"]["wakes_per_step"],
            t["arms"][a]["over100"] - t["arms"]["A"]["over100"],
        )
        for a in "WCB"
    }
    result["binaries"] = binaries
    result["inputs"] = {
        name: probe.sha(folder / name)
        for name in ("settle.jsonl", "trace/settle.jsonl", "trace/trace-run.jsonl", "trace/wakeups.jsonl.gz")
    }
    sources = (
        "protocol.md",
        "restart.md",
        "restart.py",
        "paired-loads.md",
        "power-restart.md",
        "paired_loads.py",
        "build.py",
        "checks.go.txt",
        "residency.go.txt",
        "diagnostic.go.txt",
        "cpu.go.txt",
        "collect.py",
        "runtime.py",
        "score.py",
        "G.json",
        "T.json",
        "../prepare.py",
        "../panel.py",
        "../caller/paired.py",
        "../caller/evaluate.py",
        "../channels/notify.py",
        "../channels/settle.py",
        "../channels/score_channels.py",
        "../channels/runtime/observe.py",
        "../channels/runtime/extract.py",
        "../../resident.py",
    )
    result["sources"] = {name: probe.sha(HERE / name) for name in sources}
    return result


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE), indent=2))
