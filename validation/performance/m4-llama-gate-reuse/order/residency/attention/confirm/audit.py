# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay ordinary M/F process pairs and check every crossover and parent."""

from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from order.residency import score as parent
from order.residency.attention import panel, report
from order.residency.attention.confirm import run
from order.panel import require, load, probe

HERE = run.HERE


def originals():
    current = run.manifests()
    builds = {a: load(HERE / "interrupted", a + ".json") for a in "MF"}
    for arm, m in builds.items():
        require(
            all(m[k] == current[arm][k] for k in ("revision", "go", "sources", "fixture_sha256")),
            "source drift",
        )
    require(builds["M"]["fixture_files"] == builds["F"]["fixture_files"], "original fixture")
    return builds


def stopped():
    directory = HERE / "interrupted"
    run.paired_loads.preflight(directory)
    rows = [json.loads(line) for line in (directory / "journal.jsonl").read_text().splitlines()]
    reader = parent.GuardedJournal(rows)
    reader.hold(30)
    builds = originals()
    reader.take("load", arm="M", binary=builds["M"]["binary_sha256"])
    reader.take("loaded", arm="M")
    reader.hold(10)
    reader.take("load", arm="F", binary=builds["F"]["binary_sha256"])
    final = rows[-1]
    require(
        reader.initial["swapouts"] == 36380 and final["memory"] == dict(free_percent=35, swapouts=69776),
        "different failure",
    )
    try:
        reader.take("loaded", arm="F")
    except ValueError as exc:
        require(str(exc) == "memory guard" and not list(reader.stream), "unexpected stop")
    else:
        raise ValueError("unobserved memory stop")
    return dict(
        replays=0,
        initial_swapouts=reader.initial["swapouts"],
        final_swapouts=final["memory"]["swapouts"],
        files={p: probe.sha(directory / p) for p in ("journal.jsonl", "settle.jsonl", "M.json", "F.json")},
    )


def private_sample(sample, expected):
    # The original private-heap test fixture predates the I/O counters.
    require(
        set(sample) == {"signature", "CPU", "ns", "allocations", "bytes", "workspace_bytes"}, "wrong fixture"
    )
    require(sample["signature"] == expected, "output mismatch")
    require(
        len(sample["ns"]) == len(sample["CPU"]) == 7 and all(type(n) is int and n > 0 for n in sample["ns"]),
        "elapsed",
    )
    for user, system in sample["CPU"]:
        require(type(user) is int and type(system) is int and user > 0 and system >= 0, "CPU clocks")
    require(
        all(type(sample[k]) is int and sample[k] >= 0 for k in ("bytes", "workspace_bytes", "allocations")),
        "memory accounting",
    )


def read(rows, private=False):
    reader = parent.GuardedJournal(rows)
    reader.hold(30)
    for a, m in (originals() if private else run.manifests()).items():
        reader.take("load", arm=a, binary=m["binary_sha256"])
        if private:
            require("packed_bytes" not in reader.take("loaded", arm=a), "private storage")
        else:
            reader.take("loaded", arm=a, packed_bytes=1344 << 20)
        reader.hold(10)
    cells = {name: [] for name in panel.CELLS}
    for b in (1, 2):
        for cell in panel.cells(b):
            meta = dict(batch=b, cell=cell)
            endpoint, sig = panel.fixture(cell)
            for a in "MF":
                reader.take("parent", **meta, arm=a, loaded=endpoint)
            for i, a in run.schedule(b, cell):
                r = reader.take("sample", **meta, arm=a, pair=i)
                (private_sample if private else run.validate)(r["sample"], sig)
                cells[cell].append(r)
            for a in "MF":
                reader.take("verified", **meta, arm=a, parent=endpoint["endpoint"])
    reader.take("after")
    env = reader.finish()
    env["replays"] = sum(map(len, cells.values()))
    require(env["replays"] == 108 and env["initial_swapouts"] == env["final_swapouts"], "panel drift")
    return cells, env


def summarize(rows, target):
    samples = dict(M=[], F=[])
    groups, controls, passes = [], [], {}
    for b in (1, 2):
        current = dict(M=[], F=[])
        for i in range(1, 17 if target else 5):
            pair = [r for r in rows if r["batch"] == b and r["pair"] == i]
            require(len(pair) == 2, "incomplete pair")
            a, c = pair
            if a["arm"] == c["arm"]:
                x, y = [parent.quantities(r["sample"], "T") for r in pair]
                controls.append(
                    dict(batch=b, arm=a["arm"], total=y["total"] / x["total"], cpu=y["cpu"] / x["cpu"])
                )
                continue
            group = {}
            for r in pair:
                arm, s = r["arm"], r["sample"]
                group[arm] = parent.quantities(s, "T")
                samples[arm].append(s)
                current[arm].append(s)
            groups.append((b, group))
        passes[str(b)] = {}
        for arm, series in current.items():
            t = parent.by_arm(series, "T")
            passes[str(b)][arm] = {
                k: t[k] for k in ("steps", "over100", "wall_ns", "cpu_ns", "forwards_per_second")
            }
        expected = 6 if target else 2
        orders = Counter("".join(g) for k, g in groups if k == b)
        require(orders == {"MF": expected, "FM": expected}, "unbalanced crossover")
    require(Counter(c["arm"] for c in controls) == ({"M": 4, "F": 4} if target else {}), "same-arm drift")
    workspaces = {r["sample"]["workspace_bytes"] for r in rows}
    require(len(workspaces) == 1, "float workspace drift")
    ratios = (
        parent.compare(groups, "FM", "ratios") if target else {"total": report.control_ratio(groups, "FM")}
    )
    return dict(
        arms={a: parent.by_arm(v, "T") for a, v in samples.items()},
        passes=passes,
        ratios=ratios,
        controls=controls,
        workspace_bytes=workspaces.pop(),
    )


def decision(cells):
    target = cells["target"]
    r = target["ratios"]
    t = r["total"]
    checks = dict(
        elapsed=t["ratio"] <= 0.98,
        wins=t["wins"] >= 18,
        direction=max(t["strata"].values()) < 1,
        cpu=r["cpu"]["ratio"] <= 1.01,
        maximum=r["maximum"]["ratio"] <= 1.01,
        slow_steps=target["arms"]["F"]["over100"] <= target["arms"]["M"]["over100"],
        short=cells["short"]["ratios"]["total"]["ratio"] <= 1.05,
        dual=cells["dual"]["ratios"]["total"]["ratio"] <= 1.05,
    )
    return dict(checks=checks, passed=all(checks.values()))


def score(folder=HERE, private=False):
    run.paired_loads.preflight(folder)
    if private:
        window = [json.loads(line) for line in (folder / "settle.jsonl").read_text().splitlines()][-13:]
        require(min(v["memory"]["free_percent"] for v in window) >= 60, "private heap preflight")
    require(load(HERE.parent, "result.json")["screen"]["FM"]["passed"], "prior screen")
    path, opener = parent.evaluate.journal(folder)
    with opener(path, "rb") as f:
        cells, env = read(map(json.loads, f), private)
    results = {k: summarize(rows, k == "target") for k, rows in cells.items()}
    if not private:
        for k, records in cells.items():
            for arm in "MF":
                counts = [v for r in records if r["arm"] == arm for v in r["sample"]["IO"]]
                results[k]["arms"][arm]["all_major_faults"] = sum(v[0] for v in counts)
                results[k]["arms"][arm]["all_block_inputs"] = sum(v[1] for v in counts)
    files = (
        "protocol.md",
        "memory.md",
        "private.md",
        "headroom.py",
        "mapped.go.txt",
        "direct.py",
        "run.py",
        "audit.py",
        "M.json",
        "F.json",
        "../panel.py",
        "../report.py",
        "../result.json",
        "../lane.go.txt",
        "../checks.go.txt",
        "../../score.py",
        "../../paired_loads.py",
        "../../restart.py",
        "../../build.py",
        "../../cpu.go.txt",
        "../../residency.go.txt",
        "../../../channels/score_channels.py",
        "../../../../resident.py",
    )
    return dict(
        environment=env,
        private_heap=private,
        collector_revision="88eee2245fdace17c27868da74b98098492a4f0a"
        if private
        else "417ae88c3fba8d7658da6818fa6bf9acaa0de248",
        interrupted=stopped(),
        cells=results,
        screen=decision(results),
        binaries={a: b["binary_sha256"] for a, b in (originals() if private else run.manifests()).items()},
        journal=probe.sha(path),
        preflight=probe.sha(folder / "settle.jsonl"),
        sources={k: probe.sha(HERE / k) for k in files},
    )


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path)
    cli.add_argument("--private", action="store_true")
    args = cli.parse_args()
    directory = args.folder or (HERE / "private" if args.private else HERE)
    print(json.dumps(score(directory.resolve(), args.private), indent=2))
