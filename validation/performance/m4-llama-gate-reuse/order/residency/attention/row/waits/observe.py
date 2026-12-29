# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the private-heap crossover. Keep raw diagnostic traces local."""

from contextlib import contextmanager
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import reference as ref, stage
from order.panel import load, probe, require, worker

previous = ref.panel.previous


def cells(mode):
    require(mode in stage.SELECTORS or mode in stage.TRACES or mode == "H", "unknown observation")
    if mode in ("H", "J", "Y"):
        for cell in previous.CELLS:
            yield 0, cell
    if mode in ("T", "H", "J", "Y"):
        for batch in (1, 2):
            for cell in previous.cells(batch):
                yield batch, cell
    else:
        yield 1, "dual"
        yield 1, "target"
        if mode in stage.PROBES:
            yield 2, "target"
            yield 2, "dual"


def schedule(mode, batch, cell):
    if mode in ("H", "J", "Y") and batch == 0:
        for arm in stage.arms(mode):
            yield "ready", 0, arm
        return
    key = "target" if cell == "dual" and mode in ("T", "H", "J", "Y") else "dual"
    for kind, group, old in previous.schedule(batch, key):
        yield kind, group, stage.arms(mode)[previous.ARMS.index(old)]


def shapes(arm, cell, step):
    """Tasks and work should match every layer, in order."""
    rows, prefix = previous.CELLS[cell]
    attn = rows * 3072 * (prefix + step + 1)
    proj = rows * 3072 * 3072
    gate = rows * 8192 * 3072
    qkv = rows * 5120 * 3072
    if cell == "target" or cell == "dual" and arm in ("D", "E"):
        layer = [("prefix", 4, qkv + attn), ("O", 96, proj), ("gate_up", 4, gate * 2)]
    elif cell == "dual" and arm == "Q":
        layer = [
            ("QKV", 4, qkv),
            ("attention", 4, attn),
            ("O", 96, proj),
            ("gate", 256, gate),
            ("up", 256, gate),
        ]
    elif cell == "dual" and arm in ("P", "C", "S", "N", "A"):
        layer = [("QKV", 4, qkv), ("attention", 4, attn), ("O", 96, proj), ("gate_up", 4, gate * 2)]
    else:
        layer = [
            ("Q", 96, proj),
            ("K", 32, proj // 3),
            ("V", 32, proj // 3),
            ("attention", 4, attn),
            ("O", 96, proj),
            ("gate", 256, gate),
            ("up", 256, gate),
        ]
    return (layer + [("down", 96, gate)]) * 28 + [("head", 4008, rows * 3072 * 128256)]


def verify(mode, arm, cell, sample, signature):
    ordinary = dict(sample)
    if mode in stage.PROBES:
        waves = ordinary.pop("Waves")
        gaps = ordinary.pop("Gaps") if mode == "X" else None
        if gaps is not None:
            require(len(gaps) == 7, "missing gaps")
        require(len(waves) == 7, "missing clocks")
        for step, groups in enumerate(waves):
            expected = shapes(arm, cell, step)
            require(len(groups) == len(expected), "group count")
            for row, (name, n, work) in zip(groups, expected):
                require(len(row) == 20 and all(type(v) is int and v >= 0 for v in row), "clock type")
                require(row[:2] == [n, work], f"wrong {name} work {row[:2]}")
                sent, joined = row[2:4]
                prior = 0
                for j in range(4, 20, 4):
                    start, begin, end, worker_id = row[j : j + 4]
                    require(
                        prior <= start <= sent <= joined and start <= begin < end <= joined, "clock order"
                    )
                    require(worker_id < 4, "worker id")
                    prior = start
            span = sum(r[3] for r in groups)
            if gaps is not None:
                values = gaps[step]
                require(
                    len(values) == len(groups)
                    and values[0] == 0
                    and all(type(v) is int and v >= 0 for v in values),
                    "invalid gaps",
                )
                span += sum(values)
            require(span <= ordinary["ns"][step], "overlapping groups")
    ref.pair.original.validate(ordinary, signature)


@contextmanager
def resident(folder, model, mode):
    if mode not in stage.TRACES:
        with worker(folder, model, "T" if mode == "H" else mode, "resident") as child:
            yield child
        return
    require((folder / "T").samefile(folder / executable(mode)), "trace alias drift")
    with (folder / "trace.log").open("xb") as log:
        child = ref.TraceResident(folder, model, log)
        try:
            ref.hello(child)
            yield child
            require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "trace exit")
        finally:
            child.stop()


def executable(mode):
    return "T" if mode == "H" else stage.TRACES.get(mode, mode)


def manifest(folder, mode):
    key = executable(mode)
    info = load(folder, key + ".json")
    z = ref.pair.manifests("Z")["Z"]
    require(all(info[k] == z[k] for k in ("revision", "go", "sources", "fixture_sha256")), "source drift")
    diag = info["diagnostic"]
    require(
        diag["reference"] == z["diagnostic"]["runtime"] and diag["cpu"] == z["diagnostic"]["cpu"],
        "clock drift",
    )
    require(
        diag["policy"] == key and diag["storage"] == "heap" and diag["protocol"] == stage.design(key),
        "build mismatch",
    )
    return info


def protocol(mode):
    return probe.sha(HERE / "readiness.md") if mode == "H" else stage.design(mode)


def run(folder, model, mode):
    info = manifest(folder, mode)
    key = info["diagnostic"]["policy"]
    require(
        probe.sha(folder / key) == info["binary_sha256"] and probe.command("go", "version") == info["go"],
        "wrong binary",
    )
    initial = ref.preflight(folder, model, dict.fromkeys(cell for _, cell in cells(mode)))
    if mode in ("X", "Y", "K"):
        from order.residency.attention.row.waits import headroom

        require(initial == headroom.check(folder, limit=6), "load before placement comparison")
    r = ref.Recorder(folder / "journal.jsonl", initial)
    with r.log:
        r.hold(r.save("before", initial=initial, protocol=protocol(mode)), 30)
        r.save("load", mode=mode, binary=info["binary_sha256"])
        print("loading", mode, flush=True)
        with resident(folder, model, mode) as child:
            r.hold(r.save("loaded", mode=mode), 10)
            for batch, cell in cells(mode):
                n, p = previous.CELLS[cell]
                endpoint, sig = ref.fixture(cell)
                value = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                r.save("parent", batch=batch, cell=cell, loaded=value)
                require(value == endpoint, "wrong snapshot")
                for kind, group, arm in schedule(mode, batch, cell):
                    s = child.request("decode", arm=arm)
                    r.save("sample", batch=batch, cell=cell, kind=kind, group=group, arm=arm, sample=s)
                    verify(mode, arm, cell, s, sig)
                value = child.request("verify")
                r.save("verified", batch=batch, cell=cell, parent=value)
                require(value == endpoint["endpoint"], "changed KV")
                print("verified", mode, batch, cell, flush=True)
        r.save(
            "after",
            **(dict(trace_sha256=probe.sha(folder / "runtime.trace")) if mode in stage.TRACES else {}),
        )


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3])
