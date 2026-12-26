# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Change loading order alone. Never use this control for adoption."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import pair, panel
from order.panel import load, require, probe


def step(sample, i):
    user, system = sample["CPU"][i]
    faults, inputs = sample["IO"][i]
    return dict(ns=sample["ns"][i], cpu=user + system, faults=faults, inputs=inputs)


def detail(rows):
    by_pair = defaultdict(list)
    for r in rows:
        if r["event"] == "sample":
            by_pair[r["batch"], r["cell"], r["pair"]].append((r["arm"], r["sample"]))
    counters = {
        a: {kind: dict(steps=0, faults=0, inputs=0) for kind in ("warm", "mixed", "repeat")} for a in "FZ"
    }
    worst = {}
    for (batch, cell, index), values in by_pair.items():
        require(len(values) == 2, "pair size")
        half = dict(values)
        kind = "warm" if index == 0 else "repeat" if len(half) == 1 else "mixed"
        for arm, s in values:
            target = counters[arm][kind]
            for i, (faults, inputs) in enumerate(s["IO"]):
                target["steps"] += 1
                target["faults"] += faults
                target["inputs"] += inputs
                if kind != "mixed" or cell != "target":
                    continue
                if arm not in worst or s["ns"][i] > worst[arm]["observed"]["ns"]:
                    other = "F" if arm == "Z" else "Z"
                    worst[arm] = dict(
                        batch=batch, pair=index, step=i + 1, observed=step(s, i), partner=step(half[other], i)
                    )
    return counters, worst


def collection(folder, reverse):
    path, opener = pair.parent.evaluate.journal(folder)
    with opener(path, "rb") as f:
        raw = f.read()
    rows = list(map(json.loads, raw.splitlines()))
    report = pair.read(rows, panel.stable(folder), "Z", reverse=reverse)
    counters, worst = detail(rows)
    for a in "FZ":
        totals = [sum(s[k] for s in counters[a].values()) for k in ("faults", "inputs")]
        require(
            totals == report["io"][a]
            and worst[a]["observed"]["ns"] == report["cells"]["target"]["arms"][a]["worst_ns"],
            "wrong location",
        )
    return dict(
        load_order=[r["arm"] for r in rows if r["event"] == "load"],
        environment=report["environment"],
        first_target=report["first_target"],
        io=report["io"],
        io_events=report["io_events"],
        by_phase=counters,
        worst=worst,
        ratios={k: v["ratios"] for k, v in report["cells"].items()},
        protocol=rows[0]["protocol"],
        journal_sha256=hashlib.sha256(raw).hexdigest(),
        settle_sha256=probe.sha(folder / "settle.jsonl"),
    )


def stopped(folder):
    """Verify a load-only reversal without interpreting it as a zero-fault run."""
    initial = panel.stable(folder)
    rows = list(map(json.loads, (folder / "journal.jsonl").read_bytes().splitlines()))
    builds, design = pair.order("Z", True)
    reader = pair.parent.GuardedJournal(rows)
    require(reader.initial == initial and rows[0]["protocol"] == design, "preflight")
    reader.hold(30)
    reader.take("load", arm="F", binary=builds["F"]["binary_sha256"])
    reader.take("loaded", arm="F", packed_bytes=1344 << 20)
    reader.hold(10)
    reader.take("load", arm="Z", binary=builds["Z"]["binary_sha256"])
    final = rows[-1]
    memory = final["memory"]
    require(type(memory["swapouts"]) is int and memory["swapouts"] > initial["swapouts"], "no swap growth")
    # Check every other guard independently before verifying the real stop.
    adjusted = dict(final, memory=dict(memory, swapouts=initial["swapouts"]))
    panel.check(adjusted, initial, panel.collect.settle.AC)
    try:
        reader.take("loaded", arm="Z", packed_bytes=1344 << 20)
    except ValueError as exc:
        require(str(exc) == "memory guard" and not list(reader.stream), "wrong stop")
    else:
        raise ValueError("unobserved memory stop")
    return dict(
        replays=0,
        load_order=list(builds),
        binaries={a: m["binary_sha256"] for a, m in builds.items()},
        protocol=design,
        initial=initial,
        stopped=memory,
        files={p: probe.sha(folder / p) for p in ("journal.jsonl", "settle.jsonl")},
        reference=collection(HERE / "static", False),
    )


def score(folder):
    old = collection(HERE / "static", False)
    new = collection(folder, True)
    require(old["load_order"] == ["Z", "F"] and new["load_order"] == ["F", "Z"], "load order")
    require(
        old["io"] == load(HERE / "static", "result.json")["io"] == {"F": [0, 0], "Z": [11, 0]},
        "unexpected reference",
    )
    a, b = (new["io"][arm][0] for arm in "FZ")
    return dict(
        binaries={a: m["binary_sha256"] for a, m in pair.manifests("Z").items()},
        first=old,
        reversed=new,
        more_faults="F" if a > b else "Z" if b > a else "tie",
    )


if __name__ == "__main__":
    action, folder = sys.argv[1], Path(sys.argv[2]).resolve()
    if action == "run":
        pair.run(folder, Path(sys.argv[3]).resolve(), "Z", reverse=True)
    elif action == "score":
        print(json.dumps(score(folder), indent=2))
    elif action == "stopped":
        print(json.dumps(stopped(folder), indent=2))
    else:
        raise SystemExit("use run OUT MODEL, score OUT or stopped OUT")
