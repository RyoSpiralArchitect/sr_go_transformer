# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay ordered observations and keep the three different clocks separate."""

from collections import Counter, defaultdict
from itertools import groupby, permutations
from statistics import median, mean
from pathlib import Path
import hashlib
import gzip
import json
import lzma
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import observe, archive, reference as ref
from order.residency.attention.row.waits import headroom
from order.panel import load, probe, require

parent = ref.pair.parent
ARMS = observe.stage.ARMS
CONTRASTS = ("WZ", "PZ", "CZ", "CP", "CW")


def sha(value):
    return re.fullmatch("[a-f0-9]{64}", value) is not None


def read(key, root=HERE):
    folder = root / key
    hashes = load(folder, "hashes.json")
    files = {"journal.jsonl.gz", "settle.jsonl"}
    if key in ("Z", "F") or key in observe.stage.TRACES:
        files.add("events.jsonl.xz")
    if key in observe.stage.SELECTORS:
        files.add(key + ".json")
    require(
        hashes.keys() == files | {"original_journal"}
        and sha(hashes["original_journal"])
        and all(hashes[k] == probe.sha(folder / k) for k in files),
        "receipt hash",
    )
    if key in ("X", "Y", "K"):
        initial = headroom.check(folder, limit=6)
    else:
        initial = headroom.check(folder) if key == "J" else ref.panel.stable(folder)
    with gzip.open(folder / "journal.jsonl.gz", "rb") as source:
        journal = source.read()
    if key not in observe.stage.PROBES:
        require(hashlib.sha256(journal).hexdigest() == hashes["original_journal"], "journal changed")
    data = list(map(json.loads, journal.splitlines()))
    reader = parent.GuardedJournal(data)
    original = key in ("Z", "F")
    require(
        initial == reader.initial
        and data[0]["protocol"] == (probe.sha(HERE / "reference.md") if original else observe.protocol(key)),
        "preflight",
    )
    reader.hold(30)
    if original:
        info = ref.pair.manifests("Z")[key]
        reader.take("load", arm=key, binary=info["binary_sha256"])
        reader.take("loaded", arm=key, packed_bytes=1344 << 20)
        sequence = [(1, cell) for cell in ref.modes(key)]
    else:
        info = observe.manifest(root / observe.executable(key), key)
        reader.take("load", mode=key, binary=info["binary_sha256"])
        reader.take("loaded", mode=key)
        sequence = observe.cells(key)
    reader.hold(10)
    samples = []
    for batch, cell in sequence:
        expected, sig = ref.fixture(cell)
        meta = dict(cell=cell)
        if not original:
            meta["batch"] = batch
        reader.take("parent", **meta, loaded=expected)
        orders = enumerate([key] * 4) if original else observe.schedule(key, batch, cell)
        for args in orders:
            if original:
                i, arm = args
                row = reader.take("sample", **meta, repeat=i)
                row.update(arm=arm, kind="mixed" if i else "warm", batch=batch, group=i)
            else:
                kind, group, arm = args
                row = reader.take("sample", **meta, kind=kind, group=group, arm=arm)
            ref.pair.original.validate(row["sample"], sig)
            require(("path" in row) == (key in observe.stage.PROBES), "unexpected clocks")
            if key in observe.stage.PROBES:
                archive.validate_paths(row["path"], arm, cell, row["sample"]["ns"])
            require(("gaps" in row) == (key == "X"), "unexpected gap clocks")
            if key == "X":
                archive.validate_gaps(row)
            samples.append(row)
        reader.take("verified", **meta, parent=expected["endpoint"])
    last = reader.take("after")
    env = reader.finish()
    env.update(
        binary=info["binary_sha256"],
        replays=len(samples),
        forwards=len(samples) * 7,
        signature_checks=len(samples) * 8,
        minimum_preload=min(x["memory"]["free_percent"] for x in data if x["event"] == "load"),
    )
    env.pop("loading_swapouts")
    if key in ("J", "X", "Y", "K"):
        loads = [r["load_one"] for r in samples]
        env["one_minute_load"] = [min(loads), median(loads), max(loads)]
    if "events.jsonl.xz" in files:
        require(sha(last["trace_sha256"]), "missing raw trace digest")
        env["trace_sha256"] = last["trace_sha256"]
        with lzma.open(folder / "events.jsonl.xz", "rt") as source:
            for row in samples:
                row["events"] = [json.loads(next(source)) for _ in range(7)]
                for step, frame in enumerate(row["events"]):
                    validate_frame(frame, row["arm"], row["cell"], step)
            require(next(source, None) is None, "trailing events")
    return env, samples


def validate_frame(frame, arm, cell, step):
    maximum = len(observe.shapes(arm, cell, step))
    single = cell == "dual" and arm in ("W", "C", "E")
    require(
        frame.keys() == {"join", "wake", "preempt"}
        and 0 < len(frame["wake"]) <= 4 * maximum
        and 0 < len(frame["join"]) <= (1 if single else 4) * maximum,
        "unresolved scheduler counts",
    )
    for kind, n in (("wake", 4), ("join", 3), ("preempt", 2)):
        for event in frame[kind]:
            require(
                len(event) == n and all(type(i) is int and i >= 0 for i in event), "invalid scheduler event"
            )
            require(event[0] < (5 if kind == "preempt" else 4), "worker index")
            if kind == "wake":
                require(max(event[2:]) <= 1, "invalid P flag")


def delay(values, steps):
    if not values:
        return dict(events=0)
    return dict(
        events=len(values),
        per_step=len(values) / steps,
        mean_sum_ns_per_step=sum(values) / steps,
        **parent.distribution(values),
        max_ns=max(values),
        over100us=sum(v > 100_000 for v in values),
    )


def owner_parts(wall, frame):
    # Only the owner's intervals are mutually exclusive. Time waiting on
    # completions includes useful work and can overlap worker wake delays.
    blocked = sum(v[1] for v in frame["join"])
    runnable = sum(v[2] for v in frame["join"])
    preempted = sum(v[1] for v in frame["preempt"] if v[0] == 4)
    other = wall - blocked - runnable - preempted
    require(other >= 0, "overlapping owner states")
    return dict(completion_wait=blocked, runnable=runnable, preempted=preempted, other=other)


def scheduler(rows):
    events = [e for row in rows for e in row["events"]]
    n = len(events)
    wake = [x for f in events for x in f["wake"]]
    join = [x for f in events for x in f["join"]]
    pre = [x for f in events for x in f["preempt"]]
    timeline = []
    for row in rows:
        for wall, frame in zip(row["sample"]["ns"], row["events"]):
            timeline.append(dict(wall=wall, **owner_parts(wall, frame)))
    return dict(
        steps=n,
        owner_mean_ns={k: mean(v[k] for v in timeline) for k in timeline[0]},
        dispatches_per_step=len(observe.shapes(rows[0]["arm"], rows[0]["cell"], 0)),
        worker=delay([v[1] for v in wake], n),
        same_p=sum(v[2] for v in wake),
        activated_p=sum(v[3] for v in wake),
        by_resume_p={
            name: delay([v[1] for v in wake if (2 if v[3] else v[2]) == which], n)
            for which, name in enumerate(("other", "same", "activated"))
        },
        by_worker=[delay([v[1] for v in wake if v[0] == i], n) for i in range(4)],
        owner=delay([v[2] for v in join], n),
        owner_park=delay([v[1] for v in join], n),
        preempt_worker=delay([v[1] for v in pre if v[0] < 4], n),
        preempt_owner=delay([v[1] for v in pre if v[0] == 4], n),
    )


def transition(rows):
    # Sum per-step totals. Durations across the three intervals are disjoint.
    measures = defaultdict(list)
    for row in rows:
        for i, parts in enumerate(row["path"]):
            gaps = row["gaps"][i]
            span = {k: v[archive.COLUMNS.index("span")] for k, v in parts.items()}
            gate = span.get("gate_up", 0) + span.get("gate", 0) + span.get("up", 0) + gaps.get("up", 0)
            for key, ns in (
                ("gate_to_down", gate + gaps["down"] + span["down"]),
                ("gate_up", gate),
                ("before_down", gaps["down"]),
                ("down", span["down"]),
                ("between", sum(gaps.values())),
                ("outside", row["sample"]["ns"][i] - sum(span.values()) - sum(gaps.values())),
            ):
                measures[key].append(ns)
    return {k: dict(**parent.distribution(v), mean_ns=mean(v), worst_ns=max(v)) for k, v in measures.items()}


def paths(rows):
    steps = []
    positions = []
    phases = defaultdict(Counter)
    for row in rows:
        for i, parts in enumerate(row["path"]):
            current = Counter()
            for name, values in parts.items():
                group = dict(zip(archive.COLUMNS, values))
                phases[name].update(group)
                current.update(group)
            current["residual"] = row["sample"]["ns"][i] - current["span"]
            steps.append(current)
            positions.append((row, i))
    # Component medians need not sum to the median span. Means do add.
    columns = (*archive.COLUMNS, "residual")
    largest = max(range(len(steps)), key=lambda i: steps[i]["entry"])
    row, i = positions[largest]
    return dict(
        steps=len(steps),
        **({"transition": transition(rows)} if "gaps" in rows[0] else {}),
        peak_entry=dict(
            batch=row["batch"],
            group=row["group"],
            step=i,
            elapsed_ns=row["sample"]["ns"][i],
            cpu_ns=sum(row["sample"]["CPU"][i]),
            sums=dict(steps[largest]),
        ),
        tails={
            k: dict(**parent.distribution([s[k] for s in steps]), max_ns=max(s[k] for s in steps))
            for k in ("entry", "body", "tail", "residual")
        },
        median_per_step={k: median(s[k] for s in steps) for k in columns},
        mean_per_step={k: mean(s[k] for s in steps) for k in columns},
        phase_means={
            name: {k: s[k] / len(steps) for k in ("groups", *archive.PATH, "span", "spread")}
            for name, s in phases.items()
        },
    )


def diagnostics(key, root=HERE):
    env, records = read(key, root)
    summary = paths if key in observe.stage.PROBES else scheduler
    groups = defaultdict(list)
    for row in records:
        if row["kind"] == "mixed":
            groups[(row["cell"], row["arm"])].append(row)
    result = defaultdict(dict)
    for (cell, arm), rows in groups.items():
        result[cell][arm] = summary(rows)
    return dict(environment=env, cells=dict(result))


def arm_summary(samples):
    result = parent.by_arm(samples, "T")
    times = [t for s in samples for t in s["ns"]]
    result.update(parent.distribution(times))
    for k in ("allocation_bytes", "allocation_counts"):
        v = result.pop(k)
        result[k] = [min(v), median(v), max(v)]
    return result


def compare(groups, contrast):
    a, b = contrast
    if len(groups) == 24:
        return parent.compare(groups, contrast, "ratios")
    require(
        len(groups) == 8 and sum(list(g).index(a) < list(g).index(b) for _, g in groups) == 4,
        "unbalanced controls",
    )
    total = [g[a]["total"] / g[b]["total"] for _, g in groups]
    return dict(
        total=dict(
            ratio=median(total),
            wins=sum(v < 1 for v in total),
            first=median(total[:4]),
            second=median(total[4:]),
        )
    )


def summarize(rows, cell, arms=ARMS):
    contrasts = CONTRASTS if arms == ARMS else ("PZ", "DZ", "EZ", "DP", "ED", "EP")
    if arms == observe.stage.LADDER:
        contrasts = ("QZ", "PQ", "PZ", "SZ", "SP", "QP")
    by_arm = defaultdict(list)
    groups = []
    noise = []
    batches = defaultdict(list)
    mixed = [r for r in rows if r["cell"] == cell and r["kind"] != "warm"]
    for (batch, kind, index), part in groupby(mixed, key=lambda r: (r["batch"], r["kind"], r["group"])):
        group = list(part)
        if kind == "control":
            a, b = group
            require(a["arm"] == b["arm"], "bad negative control")
            noise.append(
                dict(batch=batch, arm=a["arm"], total=sum(b["sample"]["ns"]) / sum(a["sample"]["ns"]))
            )
        else:
            values = {}
            for r in group:
                v, s = r["arm"], r["sample"]
                values[v] = parent.quantities(s, "T")
                by_arm[v].append(s)
                batches[(batch, v)].append(s)
            require(len(values) == len(group) == 4, "bad quartet")
            groups.append((batch, values))
    if cell == "dual":
        require(sorted(tuple(g) for _, g in groups) == sorted(permutations(arms)), "not all orders")
        require(Counter(c["arm"] for c in noise) == dict.fromkeys(arms, 2), "control coverage")
    return dict(
        arms={a: arm_summary(v) for a, v in by_arm.items()},
        comparisons={k: compare(groups, k) for k in contrasts},
        passes={str(b): {a: sum(sum(s["ns"]) for s in batches[b, a]) for a in arms} for b in (1, 2)},
        controls=noise,
    )


def memory(samples):
    workspace = {r["sample"]["workspace_bytes"] for r in samples}
    kv = {r["sample"]["signature"]["kv_bytes"] for r in samples}
    require(len(workspace) == len(kv) == 1, "storage drift")
    return dict(workspace_bytes=workspace.pop(), kv_bytes=kv.pop())


def candidate(cells, key, io):
    ratio = cells["dual"]["comparisons"][key]
    total = ratio["total"]
    checks = dict(
        elapsed=total["ratio"] <= 0.99,
        wins=total["wins"] >= 15,
        direction=max(total["strata"].values()) < 1,
        cpu=ratio["cpu"]["ratio"] <= 1.01,
        typical=ratio["typical"]["ratio"] <= 1,
        maximum=ratio["maximum"]["ratio"] <= 1.02,
        io=not any(io),
    )
    for control in ("short", "target"):
        checks[control] = cells[control]["comparisons"][key]["total"]["ratio"] <= 1.02
    return dict(checks=checks, passed=all(checks.values()))


def io_events(rows):
    return [
        dict(
            cell=r["cell"],
            batch=r["batch"],
            group=r["group"],
            kind=r["kind"],
            arm=r["arm"],
            step=i,
            major=v[0],
            block_input=v[1],
        )
        for r in rows
        for i, v in enumerate(r["sample"]["IO"])
        if any(v)
    ]


def ordinary(root=HERE, key="T"):
    env, all_rows = read(key, root)
    readiness = [r for r in all_rows if r["kind"] == "ready"]
    rows = [r for r in all_rows if r["kind"] != "ready"]
    require(len(rows) == 200 and len(readiness) == (12 if key in ("H", "J", "Y") else 0), "incomplete panel")
    io = list(map(sum, zip(*(v for r in rows for v in r["sample"]["IO"]))))
    cells = {}
    for cell in observe.previous.CELLS:
        cells[cell] = summarize(rows, cell, observe.stage.arms(key))
        cells[cell].update(memory([r for r in all_rows if r["cell"] == cell]))
    alternatives = "QS" if key == "Y" else observe.stage.arms(key)[1:]
    checks = {a: candidate(cells, a + "Z", io) for a in alternatives}
    if key == "Y":
        clocks = diagnostics("X", root)["cells"]["dual"]
        for a, item in checks.items():
            diff = cells["dual"]["comparisons"][a + "P"]["total"]
            item["checks"].update(
                lower=diff["ratio"] < 1,
                wins_over_P=diff["wins"] >= 15,
                direction_over_P=max(diff["strata"].values()) < 1,
            )
            if a == "S":

                def gap(v):
                    return clocks[v]["transition"]["before_down"]["median_ns"]

                item["checks"]["before_down"] = gap("S") < gap("P")
            item["passed"] = all(item["checks"].values())
    if key == "J":
        ratios = cells["dual"]["comparisons"]
        for a in ("D", "E"):
            item = checks[a]
            item["checks"]["over_grouped"] = (
                ratios[a + "Z"]["total"]["ratio"] < ratios["PZ"]["total"]["ratio"]
                and ratios[a + "P"]["total"]["ratio"] < 1
            )
            item["passed"] = all(item["checks"].values())
    passed = [a for a in checks if checks[a]["passed"]]
    selected = min(
        passed, key=lambda a: cells["dual"]["comparisons"][a + "Z"]["total"]["ratio"], default=None
    )
    return dict(
        environment=env,
        io=io,
        io_events=io_events(rows),
        readiness_io_events=io_events(readiness),
        cells=cells,
        checks=checks,
        selected=selected,
    )


def score(root=HERE):
    return {k: ordinary(root) if k == "T" else diagnostics(k, root) for k in "ZFGRT"}


def handoff(root=HERE):
    return {k: ordinary(root, k) if k == "J" else diagnostics(k, root) for k in "UVJ"}


if __name__ == "__main__":
    print(json.dumps(score(), indent=2))
