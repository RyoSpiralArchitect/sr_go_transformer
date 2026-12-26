# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay every guarded observation before comparing paired elapsed and CPU."""

from collections import Counter
import hashlib
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import panel
from order.residency.attention import report as previous
from order.residency import score as parent
from order.panel import load, probe, require

ARMS = panel.ARMS
CONTRASTS = ("RF", "BF", "DF", "BR", "DR", "DB")


def read(rows, initial, *, stopped=False):
    reader = parent.GuardedJournal(rows)
    require(reader.initial["swapouts"] == initial["swapouts"], "post-preflight swap")
    reader.hold(30)
    cells = {c: [] for c in panel.previous.CELLS}
    binary = "T" if stopped else "S"
    reader.take("load", mode="T1" if stopped else "S", binary=load(HERE, binary + ".json")["binary_sha256"])
    for batch in (1, 2):
        mode = "T" + str(batch)
        for i, cell in enumerate(panel.previous.cells(batch)):
            endpoint, signature = panel.previous.fixture(cell)
            reader.take("ready" if batch == 1 and not i else "parent", mode=mode, cell=cell, loaded=endpoint)
            if not i:
                reader.hold(10)
            for kind, index, arm in panel.schedule(batch, cell):
                if stopped and mode == "T1" and cell == "target" and len(cells[cell]) == 14:
                    row = next(reader.stream)
                    require((kind, index, arm) == ("mixed", 3, "R"), "unexpected failure point")
                    require(
                        (row["event"], row["mode"], row["cell"], row["kind"], row["pair"], row["arm"])
                        == ("sample", mode, cell, kind, index, arm),
                        "wrong stop",
                    )
                    require(row["offset"] > reader.last and next(reader.stream, None) is None, "stop order")
                    panel.verify(row["sample"], arm, cell, signature)
                    require(
                        row["power"] == panel.collect.settle.AC
                        and row["low_power"] == 0
                        and row["memory"]["free_percent"] >= 30
                        and row["memory"]["swapouts"] > reader.initial["swapouts"],
                        "missing swap stop",
                    )
                    warm = {r["arm"]: r["sample"] for r in cells[cell] if r["kind"] == "warm"}
                    fields = ("bytes", "allocations", "workspace_bytes", "StagedBytes")
                    return dict(
                        first_target={a: {k: s[k] for k in fields} for a, s in warm.items()},
                        verified_before_stop=sum(map(len, cells.values())),
                        last_match=True,
                        before=reader.initial["swapouts"],
                        stopped=row["memory"],
                    )
                row = reader.take("sample", mode=mode, cell=cell, kind=kind, pair=index, arm=arm)
                panel.verify(row["sample"], arm, cell, signature)
                cells[cell].append(row)
            reader.take("verified", mode=mode, cell=cell, parent=endpoint["endpoint"])
    reader.take("after", mode="S")
    env = reader.finish()
    env["replays"] = sum(map(len, cells.values()))
    require(env["replays"] == 200, "replay count")
    return cells, env


def summarize(rows, target):
    samples = {a: [] for a in ARMS}
    groups, controls = [], []
    for batch in (1, 2):
        for i in range(1, 13 if target else 5):
            g, ctrl = {}, []
            for r in rows:
                if r["pair"] != i or r["mode"] != "T" + str(batch):
                    continue
                a, s = r["arm"], r["sample"]
                if r["kind"] == "control":
                    ctrl.append((a, sum(s["ns"])))
                elif r["kind"] == "mixed":
                    g[a] = parent.quantities(s, "T")
                    samples[a].append(s)
            if ctrl:
                (a, x), (b, y) = ctrl
                require(a == b, "control drift")
                controls.append(dict(batch=batch, arm=a, total=y / x))
            require(set(g) == set(ARMS), "missing arm")
            groups.append((batch, g))
    if target:
        require(sorted(tuple(g) for _, g in groups) == sorted(permutations(ARMS)), "order drift")
        require(Counter(c["arm"] for c in controls) == dict.fromkeys(ARMS, 2), "same-arm repeats")
        comparisons = {c: parent.compare(groups, c, "ratios") for c in CONTRASTS}
    else:
        require(len(groups) == 8 and not controls, "wrong control count")
        comparisons = {c: previous.control_ratio(groups, c) for c in CONTRASTS}
    workspace = {r["sample"]["workspace_bytes"] for r in rows if r["kind"] == "mixed"}
    require(len(workspace) == 1, "float workspace drift")
    stats = {}
    for arm, ss in samples.items():
        stats[arm] = parent.by_arm(ss, "T")
        for field in ("bytes", "allocations"):
            values = stats[arm].pop("allocation_bytes" if field == "bytes" else "allocation_counts")
            stats[arm][field] = dict(min=min(values), median=median(values), max=max(values))
        stats[arm]["staged_bytes"] = ss[0]["StagedBytes"]
    return dict(arms=stats, controls=controls, comparisons=comparisons, workspace_bytes=workspace.pop())


def fresh(rows, tag):
    """Keep first-use allocation counts distinct from warm timing ratios."""
    return {
        r["arm"]: {k: r["sample"][k] for k in ("bytes", "allocations", "workspace_bytes")}
        for r in rows
        if r.get("kind") == "warm" and r["mode"] == tag
    }


def decision(results):
    t = results["target"]
    decisions = {}
    for a in ARMS[1:]:
        c = a + "F"
        m = t["comparisons"][c]
        tests = {key: m[key]["ratio"] <= 1.02 for key in ("total", "typical", "cpu")}
        tests["maximum"] = m["maximum"]["ratio"] <= 1.05
        tests["strata"] = max(m["total"]["strata"].values()) <= 1.03
        for k in ("short", "dual"):
            tests[k] = results[k]["comparisons"][c]["ratio"] <= 1.05
        tests["memory"] = t["arms"][a]["staged_bytes"] < t["arms"]["F"]["staged_bytes"]
        # Apply the previous speed screen with the unrelated wake test excluded.
        prior = parent.screen(m, 0, t["arms"][a]["over100"] - t["arms"]["F"]["over100"])
        prior["required"].pop("wakes")
        prior["passed"] = prior["passed"] and tests["short"] and tests["dual"]
        decisions[a] = dict(checks=tests, shortlisted=all(tests.values()), speed=prior)
    ranked = sorted(
        (panel.SCRATCH[a], t["comparisons"][a + "F"]["total"]["ratio"], a)
        for a in decisions
        if decisions[a]["shortlisted"]
    )
    return dict(arms=decisions, preferred=ranked[0][2] if ranked else None)


def interrupted(folder=HERE / "interrupted"):
    initial = panel.stable(folder)
    path, opener = parent.evaluate.journal(folder)
    with opener(path, "rb") as stream:
        return read(map(json.loads, stream), initial, stopped=True)


def unloaded(folder=HERE / "interrupted-2"):
    last = panel.stable(folder)
    rows = list(map(json.loads, (folder / "journal.jsonl").read_text().splitlines()))
    reader = parent.GuardedJournal(rows)
    require(reader.initial["swapouts"] == last["swapouts"], "post-preflight swap")
    reader.hold(30)
    reader.take("load", mode="T1", binary=load(HERE, "T.json")["binary_sha256"])
    reader.take("ready", mode="T1", cell="short", loaded=panel.previous.fixture("short")[0])
    require(
        rows[-1]["event"] == "hold" and rows[-1]["memory"]["swapouts"] > reader.initial["swapouts"],
        "expected swap after load",
    )
    try:
        reader.take("hold")
    except ValueError as exc:
        require(str(exc) == "memory guard" and not list(reader.stream), "wrong guard")
    else:
        raise ValueError("missed memory stop")
    return dict(replays=0, initial=last["swapouts"], ready=reader.initial, stopped=rows[-1]["memory"])


def score(folder=HERE):
    initial = panel.stable(folder)
    path, opener = parent.evaluate.journal(folder)
    ref, base = load(HERE, "T.json"), load(HERE.parent, "T.json")
    single = load(HERE, "S.json")
    require(
        all(single[k] == ref[k] for k in ("revision", "go", "sources", "fixture_sha256"))
        and single["diagnostic"] == dict(**ref["diagnostic"], single=probe.sha(HERE / "single.md"))
        and single["fixture_files"]["fixed_comparison_test.go"]
        == ref["fixture_files"]["fixed_comparison_test.go"]
        and single["binary_sha256"] != ref["binary_sha256"],
        "resident revision drift",
    )
    require(ref["diagnostic"]["protocol"] == probe.sha(HERE / "protocol.md"), "protocol drift")
    require(all(ref[k] == base[k] for k in ("revision", "go", "sources", "fixture_sha256")), "source drift")
    require(ref["binary_sha256"] != base["binary_sha256"], "wrong executable")
    with opener(path, "rb") as stream:
        raw = stream.read()
    cells, env = read(map(json.loads, raw.splitlines()), initial)
    results = {k: summarize(rows, k == "target") for k, rows in cells.items()}
    manifest = [
        "protocol.md",
        "build.py",
        "lane.go.txt",
        "check.py",
        "checks.go.txt",
        "codes.go.txt",
        "export.py",
        "restart.md",
        "panel.py",
        "report.py",
        "T.json",
        "S.json",
        "single.md",
        "../panel.py",
        "../report.py",
        "../lane.go.txt",
        "../confirm/direct.py",
        "../../build.py",
        "../../score.py",
        "../../residency.go.txt",
        "../../cpu.go.txt",
        "../../../channels/score_channels.py",
        "../../../../resident.py",
    ]
    return dict(
        interrupted=interrupted(),
        interrupted_2=unloaded(),
        environment=env,
        first_target={tag: fresh(cells["target"], tag) for tag in ("T1", "T2")},
        cells=results,
        decision=decision(results),
        inputs={name: probe.sha(HERE / name) for name in manifest},
        settle_sha256=probe.sha(folder / "settle.jsonl"),
        journal_sha256=hashlib.sha256(raw).hexdigest(),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--interrupted"]:
        print(json.dumps(interrupted(), indent=2))
    else:
        print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
