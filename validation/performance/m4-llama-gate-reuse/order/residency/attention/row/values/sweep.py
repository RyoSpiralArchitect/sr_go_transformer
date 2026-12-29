# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Guarded three-way replays with the original two-way decision rules."""

import gzip
from itertools import groupby
import json
from pathlib import Path
import shutil
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
if __package__:
    from . import make
else:
    import make
from order.residency.attention.row.waits import direct, headroom, one, reference as ref, report
from order.panel import load, probe, require, worker

ORDERS = ("forward", "reverse")
MIXED = ("ZNA", "ANZ", "NAZ", "ZAN", "AZN", "NZA")


def schedule(order, batch, cell):
    require(order in ORDERS, "unknown order")
    old = one.schedule("ZN", batch, cell)
    mixed = iter(MIXED * 2)
    for idx, group in groupby(old, lambda v: v[0]):
        pair = "".join(arm for _, arm in group)
        if not idx:
            arms = "ZNA"
        elif pair == "ZZ":
            arms = "ZZNN"
        elif pair == "NN":
            arms = "AA"
        else:
            require(pair in ("ZN", "NZ"), "bad pair")
            arms = next(mixed)
        if (order == "reverse") != (batch == 2):
            arms = arms[::-1]
        yield from ((idx, arm) for arm in arms)


def run(folder, model, order):
    info = make.manifest(folder)
    binary = info["binary_sha256"]
    require(
        probe.sha(folder / "three") == binary and probe.command("go", "version") == info["go"], "wrong binary"
    )
    initial = ref.preflight(folder, model, direct.panel.CELLS)
    require(initial == headroom.check(folder, 6) and initial["free_percent"] >= 60, "load preflight")
    log = ref.Recorder(folder / "journal.jsonl", initial)
    with log.log:
        log.hold(log.save("before", initial=initial, order=order, protocol=make.plan()), 30)
        headroom.admission(folder)
        print("loading", order, flush=True)
        log.save("load", binary=binary)
        with worker(folder, model, "three", "resident") as child:
            log.hold(log.save("loaded"), 10)
            for batch, cell in one.cells("ZN"):
                n, p = direct.panel.CELLS[cell]
                endpoint, sig = ref.fixture(cell)
                data = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                log.save("parent", batch=batch, cell=cell, loaded=data)
                require(data == endpoint, "snapshot drift")
                for i, arm in schedule(order, batch, cell):
                    s = child.request("decode", arm=arm)
                    log.save("sample", batch=batch, cell=cell, pair=i, arm=arm, sample=s)
                    ref.pair.original.validate(s, sig)
                data = child.request("verify")
                log.save("verified", batch=batch, cell=cell, parent=data)
                require(data == endpoint["endpoint"], "changed parent")
                print("complete", order, batch, cell, flush=True)
        log.save("after")


def inventory(folder):
    return {f: probe.sha(folder / f) for f in ("three.json", "settle.jsonl", "journal.jsonl.gz")}


def read(folder, order):
    binary = make.manifest(folder)["binary_sha256"]
    path = folder / "journal.jsonl"
    if path.exists():
        require(not (folder / "hashes.json").exists(), "unexpected raw journal")
        src = path.open("rb")
    else:
        digests = load(folder, "hashes.json")
        raw = digests.pop("original_journal")
        require(digests == inventory(folder), "archive drift")
        with gzip.open(folder / "journal.jsonl.gz", "rt") as f:
            require(make.shared.checksums(f.read()) == raw, "journal drift")
        src = gzip.open(folder / "journal.jsonl.gz", "rb")
    with src as f:
        rows = list(map(json.loads, f))
    headroom.admission(folder, rows)
    reader = report.parent.GuardedJournal(rows)
    require(
        reader.initial == headroom.check(folder, 6)
        and rows[0]["protocol"] == make.plan()
        and rows[0]["order"] == order,
        "preflight",
    )
    reader.hold(30)
    reader.take("load", binary=binary)
    reader.take("loaded")
    reader.hold(10)
    data = {c: [] for c in direct.panel.CELLS}
    readiness, observed = [], []
    for batch, cell in one.cells("ZN"):
        endpoint, sig = ref.fixture(cell)
        reader.take("parent", batch=batch, cell=cell, loaded=endpoint)
        for i, arm in schedule(order, batch, cell):
            event = reader.take("sample", batch=batch, cell=cell, pair=i, arm=arm)
            ref.pair.original.validate(event["sample"], sig)
            observed.append(event["load_one"])
            (data[cell] if batch else readiness).append(event)
        reader.take("verified", batch=batch, cell=cell, parent=endpoint["endpoint"])
    reader.take("after")
    env = reader.finish()
    env.pop("loading_swapouts")
    require(len(observed) == 171 and len(readiness) == 9, "bad schedule")
    for cell, group in data.items():
        report.memory(group + [r for r in readiness if r["cell"] == cell])
    env.update(
        binary=binary,
        one_minute_load=[min(observed), median(observed), max(observed)],
        all_replays=len(observed),
        replays=sum(map(len, data.values())),
        readiness=[
            dict(
                arm=v["arm"],
                cell=v["cell"],
                total_ns=sum(v["sample"]["ns"]),
                io=list(map(sum, zip(*v["sample"]["IO"]))),
            )
            for v in readiness
        ],
    )
    return data, env


def compare(data, env, baseline):
    require(baseline in ("N", "Z"), "bad control")
    # The archived scorer names its reference Z. Translate just the
    # projected reference labels at its boundary and restore them below.
    projected = {
        cell: [dict(v, arm="A" if v["arm"] == "A" else "Z") for v in values if v["arm"] in (baseline, "A")]
        for cell, values in data.items()
    }
    result = direct.assess(projected, env, "A")
    result.pop("environment")
    result.pop("screened")
    result["reference"] = baseline
    io = {
        a: list(
            map(
                sum,
                zip(
                    *(v for group in data.values() for r in group if r["arm"] == a for v in r["sample"]["IO"])
                ),
            )
        )
        for a in "ZNA"
    }
    result["io"] = io
    checks = result["checks"]
    checks["io"] = not any(map(sum, io.values()))
    checks["readiness_io"] = not any(any(r["io"]) for r in env["readiness"])
    result["passed"] = all(checks.values())
    if baseline == "N":
        for cell in result["cells"].values():
            for d in (cell["arms"], *cell["passes"].values()):
                d["N"] = d.pop("Z")
            for item in cell["controls"]:
                if item["arm"] == "Z":
                    item["arm"] = "N"
            ratios = cell["ratios"]["total"]
            if "Z_first" in ratios:
                ratios["N_first"] = ratios.pop("Z_first")
    return result


def score_one(folder, order):
    data, env = read(folder, order)
    results = {a: compare(data, env, a) for a in "ZN"}
    return dict(environment=env, by_reference=results, passed=all(v["passed"] for v in results.values()))


def score(root):
    require(make.manifest(root / "forward") == make.manifest(root / "reverse"), "changed executable")
    runs = {o: score_one(root / o, o) for o in ORDERS}
    return dict(runs=runs, passed=all(r["passed"] for r in runs.values()))


def save(folder, target, order):
    original = read(folder, order)
    target.mkdir(parents=True)
    for name in ("three.json", "settle.jsonl"):
        shutil.copyfile(folder / name, target / name)
    path = folder / "journal.jsonl"
    with (target / "journal.jsonl.gz").open("xb") as dest:
        with gzip.GzipFile(filename="", fileobj=dest, mode="wb", mtime=0) as g:
            g.write(path.read_bytes())
    hashes = inventory(target)
    hashes["original_journal"] = probe.sha(path)
    (target / "hashes.json").write_text(json.dumps(hashes, indent=2) + "\n")
    require(read(target, order) == original, "archive drift")


if __name__ == "__main__":
    cmd = sys.argv[1]
    root = Path(sys.argv[2]).resolve()
    if cmd == "run":
        mode = sys.argv[3]
        require(mode in ORDERS, "bad order")
        run(root, Path(sys.argv[4]).resolve(), mode)
        print(mode, score_one(root, mode)["passed"])
    elif cmd == "save":
        for mode in ORDERS:
            save(root / mode, HERE / mode, mode)
    elif cmd == "score":
        print(json.dumps(score(root), indent=2))
    else:
        raise ValueError("unknown command")
