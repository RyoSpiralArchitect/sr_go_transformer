# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the two-pass attention handoff screen and its bypass controls."""

from collections import Counter
from fractions import Fraction
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from order.residency.attention import panel
from order.residency import score as parent
from order.panel import require, load, probe

HERE = panel.HERE
CONTRASTS = ("CA", "FC", "AM", "CM", "FM", "FA")


def read(rows):
    reader = parent.GuardedJournal(rows)
    reader.hold(30)
    cells = {name: [] for name in panel.CELLS}
    for batch in (1, 2):
        if batch == 2:
            reader.take("rest")
            reader.hold(60, "rest")
        mode = "T" + str(batch)
        reader.take("load", mode=mode, binary=load(HERE, "T.json")["binary_sha256"])
        for i, cell in enumerate(panel.cells(batch)):
            endpoint, signature = panel.fixture(cell)
            reader.take("ready" if not i else "parent", mode=mode, cell=cell, loaded=endpoint)
            if not i:
                reader.hold(10)
            staged = 0
            for kind, index, arm in panel.schedule(batch, cell):
                row = reader.take("sample", mode=mode, cell=cell, kind=kind, pair=index, arm=arm)
                s = row["sample"]
                panel.verify(s, arm, cell, signature)
                if arm == "F" and cell == "target":
                    staged = 131072
                require(s["StagedBytes"] == staged, "scratch lifetime")
                cells[cell].append(row)
            reader.take("verified", mode=mode, cell=cell, parent=endpoint["endpoint"])
        reader.take("after", mode=mode)
    env = reader.finish()
    env["replays"] = sum(map(len, cells.values()))
    require(env["replays"] == 200, "replay count")
    return cells, env


def control_ratio(groups, pair):
    a, b = pair
    ratios = []
    for _, g in groups:
        ratios.append(Fraction(g[a]["total"], g[b]["total"]))
    require(sum(list(g).index(a) < list(g).index(b) for _, g in groups) == 4, "unbalanced controls")
    return dict(
        ratio=float(median(ratios)),
        wins=sum(v < 1 for v in ratios),
        first=float(median(ratios[:4])),
        second=float(median(ratios[4:])),
    )


def summarize(rows, target):
    samples = {a: [] for a in panel.ARMS}
    groups, controls, passes = [], [], {}
    for batch in (1, 2):
        current = {a: [] for a in panel.ARMS}
        for index in range(1, 13 if target else 5):
            g = {}
            ctrl = []
            for r in rows:
                if r["pair"] != index or r["mode"] != "T" + str(batch):
                    continue
                a, s = r["arm"], r["sample"]
                if r["kind"] == "control":
                    ctrl.append((a, sum(s["ns"])))
                elif r["kind"] == "mixed":
                    g[a] = parent.quantities(s, "T")
                    samples[a].append(s)
                    current[a].append(s)
            if ctrl:
                (a, x), (b, y) = ctrl
                require(a == b, "control drift")
                controls.append(dict(batch=batch, arm=a, total=y / x))
            require(set(g) == set(panel.ARMS), "missing arm")
            groups.append((batch, g))
        passes["T" + str(batch)] = {}
        for arm, series in current.items():
            stats = parent.by_arm(series, "T")
            passes["T" + str(batch)][arm] = {
                name: stats[name]
                for name in ("steps", "over100", "forwards_per_second", "wall_ns", "cpu_ns", "busy_cores")
            }
    if target:
        require(sorted(tuple(g) for _, g in groups) == sorted(permutations(panel.ARMS)), "order drift")
        require(Counter(c["arm"] for c in controls) == dict.fromkeys(panel.ARMS, 2), "same-arm drift")
        comparisons = {c: parent.compare(groups, c, "ratios") for c in CONTRASTS}
    else:
        require(len(groups) == 8 and not controls, "wrong controls")
        comparisons = {c: control_ratio(groups, c) for c in CONTRASTS}
    workspace = {r["sample"]["workspace_bytes"] for r in rows if r["kind"] == "mixed"}
    require(len(workspace) == 1, "float workspace drift")
    return dict(
        arms={a: parent.by_arm(v, "T") for a, v in samples.items()},
        passes=passes,
        controls=controls,
        comparisons=comparisons,
        workspace_bytes=workspace.pop(),
        staged_bytes=max(r["sample"]["StagedBytes"] for r in rows),
    )


def score(folder=HERE):
    parent.collect.stable(folder)
    path, opener = parent.evaluate.journal(folder)
    ref = load(HERE, "T.json")
    prev = load(HERE.parent, "T.json")
    require(all(ref[k] == prev[k] for k in ("revision", "go", "sources", "fixture_sha256")), "source drift")
    require(
        ref["binary_sha256"] != prev["binary_sha256"] and "lane.go" in ref["diagnostic"]["files"], "wrong T"
    )
    with opener(path, "rb") as f:
        cells, env = read(map(json.loads, f))
    results = {k: summarize(rows, k == "target") for k, rows in cells.items()}
    trace = parent.wakeups(folder / "trace", panel)
    tests = {}
    t = results["target"]
    for c in CONTRASTS:
        a, b = c
        wake_ratio = trace["arms"][a]["wakes_per_step"] / trace["arms"][b]["wakes_per_step"]
        test = parent.screen(
            t["comparisons"][c], wake_ratio, t["arms"][a]["over100"] - t["arms"][b]["over100"]
        )
        guard = all(results[k]["comparisons"][a + "M"]["ratio"] <= 1.05 for k in ("short", "dual"))
        tests[c] = dict(target=test, wake_ratio=wake_ratio, controls=guard, passed=guard and test["passed"])
    files = (
        "protocol.md",
        "stage.py",
        "lane.go.txt",
        "checks.go.txt",
        "panel.py",
        "report.py",
        "T.json",
        "../build.py",
        "../residency.go.txt",
        "../cpu.go.txt",
        "../checks.go.txt",
        "../score.py",
        "../collect.py",
        "../runtime.py",
        "../../channels/score_channels.py",
        "../../panel.py",
        "../../../resident.py",
    )
    inputs = ("settle.jsonl", "trace/settle.jsonl", "trace/trace-run.jsonl", "trace/wakeups.jsonl.gz")
    return dict(
        environment=env,
        cells=results,
        runtime=trace,
        screen=tests,
        binary=ref["binary_sha256"],
        journal=probe.sha(path),
        inputs={p: probe.sha(folder / p) for p in inputs},
        sources={p: probe.sha(HERE / p) for p in files},
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE), indent=2))
