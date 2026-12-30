# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Send exactly the same four ranges in different orders, one resident at a time."""
from itertools import permutations
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from workers.worker_panel import END, FILES, PARENT, SIG, check, load, probe, require, wait_for_memory, worker

ORDERS = {"I": (0, 1, 2, 3), "R": (1, 2, 3, 0), "C": (0, 2, 1, 3), "V": (3, 2, 1, 0)}
BASES = [(0, *p) for p in permutations((1, 2, 3))]
RUNS = [(1, "L"), (1, "N"), (1, "F"), (2, "F"), (2, "N"), (2, "L")]


def rotate(base, offset):
    return tuple((v + offset) % 4 for v in base)


def diagnostic(replay, step, layer):
    # Four consecutive layers cover all cells. Each layer sees all 24
    # permutations across replays for each of the seven positions in decode.
    base = BASES[(replay + step * 3 + layer // 4) % 6]
    return rotate(base, replay // 6 + step + layer)


def schedule(batch, mode):
    yield "warm", 0, "I"
    if mode != "N":
        for i in range(24):
            yield "mixed", i + 1, i if batch == 1 else 23 - i
        return
    bases = [0, 2, 4] if batch == 1 else [5, 3, 1]
    labels = "IRCV"
    for i in range(12):
        shift = i // 3 if batch == 1 else 3 - i // 3
        for v in rotate(BASES[bases[i % 3]], shift):
            yield "mixed", i + 1, labels[v]
        if i % 3 == 2:
            for _ in range(2):
                yield "control", i + 1, labels[shift]


def plan(key):
    if isinstance(key, str):
        return [[ORDERS[key]] * 28] * 7
    return [[diagnostic(key, t, l) for l in range(28)] for t in range(7)]


def validate(mode, sample, orders):
    require(sample["signature"] == SIG, "output drift")
    require(len(sample["ns"]) == 7 and all(type(n) is int and n > 0 for n in sample["ns"]), "invalid time")
    require(("Trace" in sample) == (mode != "N"), "unexpected trace")
    if mode == "N":
        return
    require(len(sample["Trace"]) == 7, "trace length")
    for n, trace, expected in zip(sample["ns"], sample["Trace"], orders):
        require(len(trace) == 28, "layer count")
        for jobs, order in zip(trace, expected):
            require(tuple(j[0] for j in jobs) == order, "delivered range")
            for region, wid, cpu, wall, end in jobs:
                require(
                    all(type(v) is int for v in (region, wid, cpu, wall, end))
                    and 0 <= wid < 4
                    and 0 < wall <= end <= n
                    and (cpu > 0 if mode == "L" else cpu == 0),
                    "bad job",
                )


def host():
    power = probe.command("/usr/bin/pmset", "-g", "batt").splitlines()[0]
    mode = re.search(r"(?m)^\s*lowpowermode\s+(\d+)", probe.command("/usr/bin/pmset", "-g"))
    return dict(power=power, low_power=int(mode[1]) if mode else None, memory=probe.memory())


def run(folder, model):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    for mode in "LFN":
        require(load(folder, mode + ".json") == load(HERE, mode + ".json"), "manifest drift")
    initial = wait_for_memory()
    power = host()["power"]
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **kw):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **kw)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            if event == "ready":
                require(row["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
                initial.update(row["memory"])
            check(row, initial, power)
            return row["offset"]

        first = save("preflight", initial=initial)
        print("preflight", power, flush=True)
        while True:
            time.sleep(2)
            if save("stable") - first >= 30_000_000_000:
                break
        for batch, mode in RUNS:
            tag = mode + str(batch)
            save("before", run=tag)
            print("loading", tag, flush=True)
            with worker(folder, model, mode, tag) as child:
                loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "wrong KV")
                loaded_at = save("ready", run=tag, loaded=loaded)
                while True:
                    time.sleep(2)
                    if save("settle", run=tag) - loaded_at >= 10_000_000_000:
                        break
                for i, (kind, group, key) in enumerate(schedule(batch, mode)):
                    orders = plan(key)
                    sample = child.request("decode", orders=orders)
                    save("sample", run=tag, kind=kind, group=group, key=key, sample=sample)
                    validate(mode, sample, orders)
                    if i % 8 == 0:
                        print(tag, i, flush=True)
                parent = child.request("verify")
                require(parent == END["endpoint"], "mutated parent")
            save("after", run=tag, parent=parent)
            print("complete", tag, flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
