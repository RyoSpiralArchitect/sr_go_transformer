# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Score independent process pairs. Replays within a process stay together."""

from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from order.residency.attention.confirm.solo import sequence
from order.residency.attention.confirm import audit
from order.residency import score as parent
from order.panel import probe, require

HERE = sequence.HERE


def read(rows, initial, *, allow_stop=False):
    reader = parent.GuardedJournal(rows)
    require(reader.initial == initial, "preflight changed")
    builds = audit.originals()
    cells = {k: [] for k in sequence.panel.CELLS}
    replays = 0
    for meta in sequence.schedule():
        arm = meta["arm"]
        first = reader.take("memory", **meta)
        r = first
        while r["memory"]["free_percent"] < 43:
            r = reader.take("memory", **meta)
        launch = reader.take("load", **meta, binary=builds[arm]["binary_sha256"])
        require(launch["offset"] - first["offset"] < 60_000_000_000, "headroom timeout")
        if allow_stop and launch["memory"]["free_percent"] < 43:
            require(
                meta == dict(batch=2, pair=5, arm="F")
                and replays == 64
                and r["memory"]["free_percent"] == 43
                and launch["memory"] == dict(free_percent=42, swapouts=71556),
                "unexpected interruption",
            )
            # The load record was written immediately before checking headroom.
            # No child was started at this point and no trailing rows are valid.
            env = reader.finish()
            return cells, dict(env, replays=replays, blocked_before_launch=meta)
        require(launch["memory"]["free_percent"] >= 43, "load pressure")
        reader.take("loaded", **meta)
        for cell in sequence.panel.cells(meta["batch"]):
            endpoint, sig = sequence.panel.fixture(cell)
            reader.take("parent", **meta, cell=cell, loaded=endpoint)
            samples = []
            for i in range(sequence.count(cell)):
                r = reader.take("sample", **meta, cell=cell, index=i)
                audit.private_sample(r["sample"], sig)
                if i:
                    samples.append(r["sample"])
                replays += 1
            reader.take("verified", **meta, cell=cell, parent=endpoint["endpoint"])
            cells[cell].append(samples)
        reader.take("stopped", **meta)
    reader.take("after")
    env = reader.finish()
    require(replays == 128 and env["initial_swapouts"] == env["final_swapouts"], "incomplete comparison")
    return cells, dict(env, replays=replays)


def process_pairs(groups):
    require(len(groups) in (8, 16), "process count")
    pairs = []
    arms = {"F": [], "M": []}
    for i, order in enumerate(sequence.ORDERS[: len(groups) // 2]):
        processes = {}
        for arm, samples in zip(order, groups[2 * i : 2 * i + 2]):
            arms[arm].extend(samples)
            metrics = [parent.quantities(s, "T") for s in samples]
            processes[arm] = {k: median(m[k] for m in metrics) for k in metrics[0]}
        pairs.append(processes)
    return dict(pairs=pairs, arms={a: parent.by_arm(s, "T") for a, s in arms.items()})


def summarize(groups):
    require(len(groups) == 16, "incomplete comparison")
    summary = process_pairs(groups)
    pairs = summary["pairs"]
    ratios = {}
    for key in pairs[0]["M"]:
        values = [Fraction(p["F"][key], p["M"][key]) for p in pairs]
        strata = {"first": values[:4], "second": values[4:]}
        for order, label in (("FM", "before"), ("MF", "after")):
            strata[label] = [v for v, p in zip(values, pairs) if "".join(p) == order]
        require(all(len(s) == 4 for s in strata.values()), "unbalanced orders")
        ratios[key] = dict(
            ratio=float(median(values)),
            wins=sum(v < 1 for v in values),
            strata={k: float(median(s)) for k, s in strata.items()},
        )
    return dict(summary, ratios=ratios)


def decision(cells):
    target = cells["target"]
    r = target["ratios"]
    total = r["total"]
    checks = dict(
        elapsed=total["ratio"] <= 0.98,
        wins=total["wins"] >= 6,
        direction=max(total["strata"].values()) < 1,
        cpu=r["cpu"]["ratio"] <= 1.01,
        maximum=r["maximum"]["ratio"] <= 1.01,
        slow_steps=target["arms"]["F"]["over100"] <= target["arms"]["M"]["over100"],
        short=cells["short"]["ratios"]["total"]["ratio"] <= 1.05,
        dual=cells["dual"]["ratios"]["total"]["ratio"] <= 1.05,
    )
    return dict(checks=checks, passed=all(checks.values()))


def score(folder=HERE):
    path, opener = parent.evaluate.journal(folder)
    with opener(path, "rb") as stream:
        samples, env = read(map(json.loads, stream), sequence.preflight(folder), allow_stop=True)
    complete = "blocked_before_launch" not in env
    summarize_cell = summarize if complete else process_pairs
    cells = {c: summarize_cell(groups) for c, groups in samples.items()}
    files = (
        "sequence.py",
        "results.py",
        "protocol.md",
        "../audit.py",
        "../run.py",
        "../../panel.py",
        "../../../score.py",
        "../../../collect.py",
        "../../../../channels/score_channels.py",
        "../interrupted/M.json",
        "../interrupted/F.json",
    )
    return dict(
        environment=env,
        orders=list(sequence.ORDERS[: len(cells["target"]["pairs"])]),
        cells=cells,
        screen=decision(cells) if complete else None,
        journal=probe.sha(path),
        preflight=probe.sha(folder / "settle.jsonl"),
        sources={k: probe.sha(HERE / k) for k in files},
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE), indent=2))
