# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""One set of weights for Z and N. Trace, job clocks and ordinary runs stay separate."""

from contextlib import contextmanager
import gzip
from itertools import groupby
import json
from pathlib import Path
import shutil
import sys
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import (
    archive,
    direct,
    headroom,
    observe,
    overlap,
    paired_trace,
    reference as ref,
    report,
    shared,
    tails,
)
from order.panel import probe, require, worker

ORDERS = ("ZN", "NZ")
MODES = (*ORDERS, "trace", "clocks")


def executable(mode):
    require(mode in MODES, "unknown one-copy run")
    return "clocks" if mode == "clocks" else "shared"


def cells(mode):
    if mode in ORDERS:
        for batch in direct.passes("N"):
            for cell in direct.panel.cells(batch or 1):
                yield batch, cell
    else:
        for cell in paired_trace.CELLS:
            yield 1, cell


def schedule(mode, batch, cell, *, study=shared):
    if mode in ORDERS:
        events = direct.schedule(batch, cell, "N")
        for idx, group in groupby(events, lambda p: p[0]):
            first, second = group
            yield from ((first, second) if mode == "ZN" else (second, first))
    else:
        names = str.maketrans("ZN", study.DIAGNOSTIC_ARMS)
        for i, order in enumerate(paired_trace.ORDER):
            for arm in order.translate(names):
                yield i, arm


@contextmanager
def process(folder, model, mode):
    if mode != "trace":
        with worker(folder, model, executable(mode), "resident") as child:
            yield child
        return
    require((folder / "T").samefile(folder / "shared"), "trace alias")
    with (folder / "trace.log").open("xb") as log:
        child = ref.TraceResident(folder, model, log)
        try:
            ref.hello(child)
            yield child
            require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "trace exit")
        finally:
            child.stop()


def run(folder, model, mode, *, study=shared):
    name = executable(mode)
    info = study.manifest(folder, name)
    binary = info["binary_sha256"]
    require(
        probe.sha(folder / name) == binary and probe.command("go", "version") == info["go"], "wrong binary"
    )
    initial = ref.preflight(folder, model, dict.fromkeys(cell for _, cell in cells(mode)))
    require(initial == headroom.check(folder, 6) and initial["free_percent"] >= 60, "single-load preflight")
    log = ref.Recorder(folder / "journal.jsonl", initial)
    with log.log:
        log.hold(log.save("before", initial=initial, mode=mode, protocol=study.plan()), 30)
        headroom.admission(folder)
        print("loading", mode, flush=True)
        log.save("load", binary=binary)
        with process(folder, model, mode) as child:
            log.hold(log.save("loaded"), 10)
            for batch, cell in cells(mode):
                n, p = direct.panel.CELLS[cell]
                endpoint, sig = ref.fixture(cell)
                data = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                log.save("parent", batch=batch, cell=cell, loaded=data)
                require(data == endpoint, "wrong snapshot")
                for i, arm in schedule(mode, batch, cell, study=study):
                    s = child.request("decode", arm=arm)
                    log.save("sample", batch=batch, cell=cell, pair=i, arm=arm, sample=s)
                    observe.verify("X" if mode == "clocks" else "Y", arm, cell, s, sig)
                data = child.request("verify")
                log.save("verified", batch=batch, cell=cell, parent=data)
                require(data == endpoint["endpoint"], "changed parent")
                print("complete", mode, batch, cell, flush=True)
        log.save(
            "after", **(dict(trace_sha256=probe.sha(folder / "runtime.trace")) if mode == "trace" else {})
        )


def read(folder, mode, *, study=shared):
    binary = study.manifest(folder, executable(mode))["binary_sha256"]
    path = folder / "journal.jsonl"
    if not path.exists():
        hashes = json.loads((folder / "hashes.json").read_bytes())
        original = hashes.pop("original_journal")
        require(report.sha(original) and hashes == inventory(folder, mode), "damaged one-copy archive")
    with path.open() if path.exists() else gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        rows = list(map(json.loads, f))
    headroom.admission(folder, rows)
    reader = report.parent.GuardedJournal(rows)
    require(
        reader.initial == headroom.check(folder, 6)
        and reader.initial["free_percent"] >= 60
        and rows[0]["protocol"] == study.plan()
        and rows[0]["mode"] == mode,
        "preflight",
    )
    reader.hold(30)
    reader.take("load", binary=binary)
    reader.take("loaded")
    reader.hold(10)
    if mode == "trace":
        events = paired_trace.load_steps(folder, rows[-1]["trace_sha256"])
    samples = []
    for batch, cell in cells(mode):
        endpoint, sig = ref.fixture(cell)
        reader.take("parent", batch=batch, cell=cell, loaded=endpoint)
        for i, arm in schedule(mode, batch, cell, study=study):
            row = reader.take("sample", batch=batch, cell=cell, pair=i, arm=arm)
            if mode == "clocks" and path.exists():
                archive.compact(row, "X")
            sample = row["sample"]
            ref.pair.original.validate(sample, sig)
            if mode == "trace":
                frames = []
                spans = []
                for step, wall in enumerate(sample["ns"]):
                    frame, part = next(events)
                    report.validate_frame(frame, arm, cell, step)
                    report.owner_parts(wall, frame)
                    spans.append(overlap.check(part, frame, wall))
                    frames.append(frame)
                row = dict(**row, events=frames, spans=spans)
            if mode == "clocks":
                archive.validate_paths(row["path"], arm, cell, sample["ns"])
                archive.validate_gaps(row)
                row = dict(**row, group=i)
            samples.append(row)
        reader.take("verified", batch=batch, cell=cell, parent=endpoint["endpoint"])
    reader.take("after")
    env = reader.finish()
    env.pop("loading_swapouts")
    if mode == "trace":
        require(next(events, None) is None, "excess scheduler frames")
        env.update(trace=rows[-1]["trace_sha256"], archive=probe.sha(folder / "events.jsonl.gz"))
    observed = [r["load_one"] for r in samples]
    env.update(
        binary=binary,
        one_minute_load=[min(observed), median(observed), max(observed)],
        all_replays=len(samples),
    )
    for cell in set(r["cell"] for r in samples):
        report.memory([r for r in samples if r["cell"] == cell])
    return samples, env


def ordinary(folder, mode):
    require(mode in ORDERS, "wrong replay")
    samples, env = read(folder, mode)
    data = {c: [r for r in samples if r["cell"] == c and r["batch"]] for c in direct.panel.CELLS}
    env["replays"] = sum(map(len, data.values()))
    env["readiness"] = [
        dict(
            arm=v["arm"],
            cell=v["cell"],
            total_ns=sum(v["sample"]["ns"]),
            io=list(map(sum, zip(*v["sample"]["IO"]))),
        )
        for v in samples
        if not v["batch"]
    ]
    require(env["replays"] == 108 and len(env["readiness"]) == 6, "wrong replay count")
    return data, env


def diagnostics(folder, mode, *, study=shared):
    require(mode in ("trace", "clocks"), "wrong diagnostic")
    rows, env = read(folder, mode, study=study)
    require(len(rows) == 20, "wrong sample count")
    results = {}
    for cell in paired_trace.CELLS:
        results[cell] = {}
        for a in study.DIAGNOSTIC_ARMS:
            group = [r for r in rows if r["arm"] == a and r["cell"] == cell and r["pair"]]
            require(len(group) == 4, "unbalanced samples")
            if mode == "trace":
                result = paired_trace.summary(group, [d for r in group for d in r["spans"]])
            else:
                result = report.paths(group)
            # Each build has its own wall ordering and its own clock.
            result["quarters"] = tails.describe([tails.partition(r, i) for r in group for i in range(7)])
            results[cell][a] = result
    return dict(environment=env, cells=results)


def score(root):
    require(
        shared.manifest(root / "ZN", "shared") == shared.manifest(root / "NZ", "shared"), "changed binary"
    )
    runs = {order: direct.assess(*ordinary(root / order, order), "N") for order in ORDERS}
    return dict(runs=runs, passed=all(run["passed"] for run in runs.values()))


def inventory(folder, mode):
    names = [executable(mode) + ".json", "settle.jsonl", "journal.jsonl.gz"]
    if mode == "trace":
        names.append("events.jsonl.gz")
    return {name: probe.sha(folder / name) for name in names}


def save(folder, target, mode, *, study=shared):
    name = executable(mode)
    target.mkdir(parents=True)
    for filename in (name + ".json", "settle.jsonl"):
        shutil.copyfile(folder / filename, target / filename)
    if mode == "trace":
        shutil.copyfile(folder / "events.jsonl.gz", target / "events.jsonl.gz")
    with (
        (folder / "journal.jsonl").open() as src,
        (target / "journal.jsonl.gz").open("xb") as dest,
        gzip.GzipFile(filename="", fileobj=dest, mode="wb", mtime=0) as g,
    ):
        for row in map(json.loads, src):
            if mode == "clocks":
                archive.compact(row, "X")
            g.write(json.dumps(row, separators=(",", ":")).encode() + b"\n")
    hashes = inventory(target, mode)
    hashes["original_journal"] = probe.sha(folder / "journal.jsonl")
    (target / "hashes.json").write_text(json.dumps(hashes, indent=2) + "\n")
    require(read(folder, mode, study=study) == read(target, mode, study=study), "changed archive")


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    if len(sys.argv) == 2:
        print(json.dumps(score(root), indent=2))
    else:
        mode = sys.argv[2]
        if len(sys.argv) > 3:
            if sys.argv[3] != "--extract":
                run(root, Path(sys.argv[3]).resolve(), mode)
            if mode == "trace":
                paired_trace.extract(root)
        result = direct.assess(*ordinary(root, mode), "N") if mode in ORDERS else diagnostics(root, mode)
        print(json.dumps(result, indent=2))
