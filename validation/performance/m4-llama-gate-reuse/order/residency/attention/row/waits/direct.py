# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Independent, fixed-policy resident processes for Llama dual decode."""

import argparse
from contextlib import ExitStack, nullcontext
from pathlib import Path
import gzip
import json
import os
import shutil
import sys
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import reference as ref, report, stage, headroom, private
from order.panel import load, probe, require, worker

pair = ref.pair
audit = pair.audit
panel = ref.panel.previous


def trial(candidate):
    if candidate == "N":
        return private.plan("N"), 6
    if candidate == "S":
        result = load(HERE / "Y", "result.json")
        require(result["selected"] == candidate, "unqualified placement")
        return probe.sha(HERE / "confirm.md"), 6
    decision = load(HERE, "handoff.json")["J"]["selected"]
    require(candidate == (decision or "P"), "candidate drift")
    return probe.sha(HERE / "direct.md"), 10


def passes(candidate):
    return (0, 1, 2) if candidate in ("S", "N") else (1, 2)


def schedule(batch, cell, candidate):
    if batch == 0:
        require(candidate in ("S", "N"), "unexpected readiness run")
        for arm in candidate + "Z" if cell == "target" else "Z" + candidate:
            yield 0, arm
        return
    for i, arm in pair.original.schedule(batch, "target" if cell == "dual" else "dual"):
        yield i, ("Z" if arm == "M" else candidate)


def manifest(root, candidate):
    trial(candidate)
    z = pair.manifests("Z")["Z"]
    other = load(root, candidate + ".json")
    require(
        other["diagnostic"]["runtime"]
        == load(
            HERE,
            "verified-ladder.json"
            if candidate == "S"
            else "verified-handoff.json"
            if candidate in "DE"
            else "verified.json",
        )[candidate]["runtime"],
        "unverified code",
    )
    require(
        other["diagnostic"]["policy"] == candidate
        and other["diagnostic"]["storage"] == "mapped"
        and other["diagnostic"]["protocol"] == stage.design(candidate),
        "wrong policy",
    )
    require(
        all(z[k] == other[k] for k in ("revision", "go", "sources", "fixture_sha256", "fixture_files"))
        and z["diagnostic"]["cpu"] == other["diagnostic"]["cpu"],
        "different fixture or build",
    )
    return {"Z": z, candidate: other}


def setup(folder, candidate, heap_order):
    protocol, limit = trial(candidate)
    if heap_order is not None:
        require(candidate in ("S", "N") and candidate in heap_order, "private arm")
        return private.manifests(folder, heap_order), private.plan(candidate), limit
    require(candidate != "N", "compact comparison requires private storage")
    return manifest(folder, candidate), protocol, limit


def run(folder, model, candidate, *, heap_order=None):
    builds, protocol, limit = setup(folder, candidate, heap_order)
    for arm, m in builds.items():
        require(
            load(folder, arm + ".json") == m and probe.sha(folder / arm) == m["binary_sha256"], "wrong binary"
        )
    initial = ref.preflight(folder, model, panel.CELLS)
    require(initial == headroom.check(folder, limit), "storage preflight")
    if heap_order:
        require(initial["free_percent"] >= 60, "private memory preflight")
    if candidate == "S":
        require(report.ordinary(key="Y") == load(HERE / "Y", "result.json"), "screen drift")
    recorder = ref.Recorder(folder / "journal.jsonl", initial)

    def save(event, **fields):
        return recorder.save(
            event, load_one=os.getloadavg()[0], free_mib=shutil.disk_usage(folder).free >> 20, **fields
        )

    with recorder.log:
        recorder.hold(save("before", initial=initial, protocol=protocol), 30)
        if candidate == "N":
            headroom.admission(folder)
        with nullcontext() if heap_order else ref.mapped(folder) as path, ExitStack() as stack:
            residents = {}
            for arm, info in builds.items():
                print("loading", arm, flush=True)
                save("load", arm=arm, binary=info["binary_sha256"])
                residents[arm] = stack.enter_context(worker(folder, model, arm, "direct-" + arm))
                if heap_order:
                    offset = save("loaded", arm=arm, storage="heap")
                    if len(residents) == 1:
                        require(recorder.last["memory"]["free_percent"] >= 48, "private second load")
                    recorder.hold(offset, 10)
                else:
                    size = path.stat().st_size
                    require(size == 1344 << 20, "packed size")
                    if len(residents) == 2:
                        path.unlink()
                    recorder.hold(save("loaded", arm=arm, packed_bytes=size), 10)
            for batch in passes(candidate):
                for cell in panel.cells(batch or 1):
                    n, p = panel.CELLS[cell]
                    endpoint, sig = ref.fixture(cell)
                    meta = dict(batch=batch, cell=cell)
                    for arm, child in residents.items():
                        value = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                        save("parent", **meta, arm=arm, loaded=value)
                        require(value == endpoint, "wrong KV")
                    for i, arm in schedule(batch, cell, candidate):
                        sample = residents[arm].request("decode")
                        save("sample", **meta, arm=arm, pair=i, sample=sample)
                        pair.original.validate(sample, sig)
                    for arm, child in residents.items():
                        value = child.request("verify")
                        save("verified", **meta, arm=arm, parent=value)
                        require(value == endpoint["endpoint"], "changed KV")
                    print("complete", batch, cell, flush=True)
        save("after")


def read(folder, candidate, *, heap_order=None):
    builds, protocol, limit = setup(folder, candidate, heap_order)
    raw = folder / "journal.jsonl"
    with raw.open() if raw.is_file() else gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        rows = list(map(json.loads, f))
    reader = pair.parent.GuardedJournal(rows)
    if heap_order:
        require(reader.initial["free_percent"] >= 60, "private memory preflight")
    require(
        reader.initial == headroom.check(folder, limit) and rows[0]["protocol"] == protocol,
        "changed plan",
    )
    reader.hold(30)
    if candidate == "N":
        headroom.admission(folder, rows)
    for arm, m in builds.items():
        reader.take("load", arm=arm, binary=m["binary_sha256"])
        if heap_order:
            rec = reader.take("loaded", arm=arm, storage="heap")
            if arm == heap_order[0]:
                require(rec["memory"]["free_percent"] >= 48, "private second load")
        else:
            reader.take("loaded", arm=arm, packed_bytes=1344 << 20)
        reader.hold(10)
    readiness = []
    cells = {a: [] for a in panel.CELLS}
    for batch in passes(candidate):
        for cell in panel.cells(batch or 1):
            expected, sig = ref.fixture(cell)
            meta = dict(batch=batch, cell=cell)
            for arm in builds:
                reader.take("parent", **meta, arm=arm, loaded=expected)
            for i, arm in schedule(batch, cell, candidate):
                row = reader.take("sample", **meta, arm=arm, pair=i)
                pair.original.validate(row["sample"], sig)
                if batch:
                    cells[cell].append(row)
                else:
                    readiness.append(row)
            for arm in builds:
                reader.take("verified", **meta, arm=arm, parent=expected["endpoint"])
    reader.take("after")
    env = reader.finish()
    if heap_order:
        env.update(storage="heap", load_order=heap_order)
    observed = [r["load_one"] for r in rows if r["event"] == "sample"]
    env["one_minute_load"] = [min(observed), median(observed), max(observed)]
    env["disk_low_mib"] = min(r["free_mib"] for r in rows if r["event"] != "hold")
    env["replays"] = sum(map(len, cells.values()))
    require(env["replays"] == 108, "missing samples")
    if candidate in ("S", "N"):
        require(len(readiness) == 6, "missing readiness")
        env["readiness"] = [
            dict(
                arm=v["arm"],
                cell=v["cell"],
                total_ns=sum(v["sample"]["ns"]),
                io=list(map(sum, zip(*v["sample"]["IO"]))),
            )
            for v in readiness
        ]
        env["all_replays"] = env["replays"] + len(readiness)
        for name, items in cells.items():
            report.memory(items + [r for r in readiness if r["cell"] == name])
    env.pop("loading_swapouts")
    return cells, env


def summarize(rows, cell, candidate):
    # Reuse the pinned direct-pair scorer and its ordering checks.
    old = [dict(r, arm="M" if r["arm"] == "Z" else "F") for r in rows]
    result = audit.summarize(old, cell == "dual")
    for group in (result["arms"], *result["passes"].values()):
        group["Z"] = group.pop("M")
        group[candidate] = group.pop("F")
    for item in result["controls"]:
        item["arm"] = "Z" if item["arm"] == "M" else candidate
    for a in ("Z", candidate):
        samples = [
            r["sample"]
            for r in rows
            if r["arm"] == a
            and r["pair"]
            and sum(t["pair"] == r["pair"] and t["batch"] == r["batch"] and t["arm"] == a for t in rows) == 1
        ]
        result["arms"][a] = report.arm_summary(samples)
    if cell != "dual":
        pairs = [(r, s) for r, s in zip(rows[::2], rows[1::2]) if r["pair"]]
        for a in ("Z", candidate):
            v = [
                sum((s if a == "Z" else r)["sample"]["ns"]) / sum((r if a == "Z" else s)["sample"]["ns"])
                for r, s in pairs
                if r["arm"] == a
            ]
            require(len(v) == 4, "unbalanced single")
            result["ratios"]["total"][a + "_first"] = median(v)
    result.update(report.memory(rows))
    return result


def score(folder, candidate, *, heap_order=None):
    rows, env = read(folder, candidate, heap_order=heap_order)
    return assess(rows, env, candidate)


def assess(rows, env, candidate):
    cells = {name: summarize(v, name, candidate) for name, v in rows.items()}
    io = {
        a: list(
            map(
                sum,
                zip(
                    *(
                        v
                        for series in rows.values()
                        for r in series
                        if r["arm"] == a
                        for v in r["sample"]["IO"]
                    )
                ),
            )
        )
        for a in ("Z", candidate)
    }
    dual = cells["dual"]
    ratio = dual["ratios"]
    elapsed = ratio["total"]
    checks = dict(
        elapsed=elapsed["ratio"] <= 0.98,
        wins=elapsed["wins"] >= 18,
        direction=max(elapsed["strata"].values()) < 1,
        cpu=ratio["cpu"]["ratio"] <= 1.01,
        maximum=ratio["maximum"]["ratio"] <= 1.01,
        typical=ratio["typical"]["ratio"] <= 1,
        slow_steps=dual["arms"][candidate]["over100"] <= dual["arms"]["Z"]["over100"],
        short=cells["short"]["ratios"]["total"]["ratio"] <= 1.02,
        target=cells["target"]["ratios"]["total"]["ratio"] <= 1.02,
        io=not any(map(sum, io.values())),
    )
    screened = candidate == "S" or load(HERE, "handoff.json")["J"]["selected"] == candidate
    if candidate in ("S", "N"):
        checks["readiness_io"] = not any(any(r["io"]) for r in env["readiness"])
    return dict(
        environment=env,
        candidate=candidate,
        io=io,
        cells=cells,
        checks=checks,
        screened=screened,
        passed=all(checks.values()),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("candidate")
    parser.add_argument("model", type=Path, nargs="?")
    parser.add_argument("--heap-order", choices=("ZS", "SZ", "ZN", "NZ"))
    args = parser.parse_args()
    folder = args.folder.resolve()
    if args.model is not None:
        run(folder, args.model.resolve(), args.candidate, heap_order=args.heap_order)
    else:
        print(json.dumps(score(folder, args.candidate, heap_order=args.heap_order), indent=2))
