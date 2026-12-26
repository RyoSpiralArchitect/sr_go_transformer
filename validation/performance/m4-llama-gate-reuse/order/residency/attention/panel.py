# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Fresh target and bypass controls for direct QKV-to-attention handoff."""

import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from order.residency import collect, runtime
from order.panel import check, FILES, SIG, load, probe, require, worker, host, wait_for_memory

ARMS = "MACF"
PARENT = HERE.parents[2]
CELLS = {"short": (1, 128), "target": (1, 1024), "dual": (2, 1024)}
COUNTS = {"M": 225, "A": 197, "C": 141, "F": 113}


def calls(arm):
    return {"all": COUNTS[arm]}


def trace_sequence():
    for batch, order in enumerate(("MACF", "MACF", "FCAM")):
        for a in order:
            yield batch, a


def cells(batch):
    return tuple(CELLS) if batch == 1 else tuple(CELLS)[::-1]


def fixture(cell):
    sessions, prefix = CELLS[cell]
    export = load(PARENT, f"export-{sessions}-{prefix}.json")
    with (PARENT / "journal.jsonl").open() as f:
        signature = next(
            r["sample"]["signature"]
            for r in map(json.loads, f)
            if (r["sessions"], r["prefix"]) == (sessions, prefix)
        )
    require(cell != "target" or signature == SIG, "target identity")
    return dict(endpoint=export["endpoint"], file_sha256=export["file_sha256"]), signature


def schedule(batch, cell):
    require(batch in (1, 2) and cell in CELLS, "bad cell")
    if cell == "target":
        for kind, index, arm, key in collect.schedule("T" + str(batch)):
            yield kind, index, ARMS[collect.ARMS.index(arm)]
    else:
        for i in range(5):
            n = max(i - 1, 0)
            order = ARMS[n:] + ARMS[:n]
            for a in order if batch == 1 else order[::-1]:
                yield "warm" if i == 0 else "mixed", i, a


def verify(s, arm, cell, signature):
    require(s["signature"] == signature, "output drift")
    require("Trace" not in s and s["Arm"] == arm and arm in tuple(ARMS), "wrong route or probes")
    require(s["Calls"] == [COUNTS[arm] if cell == "target" else 225] * 7, "dispatch count drift")
    require(len(s["ns"]) == len(s["CPU"]) == 7 and all(type(n) is int and n > 0 for n in s["ns"]), "time")
    for cpu in s["CPU"]:
        require(len(cpu) == 2 and all(type(t) is int and t >= 0 for t in cpu) and cpu[0] > 0, "CPU time")
    for k in ("workspace_bytes", "allocations", "bytes"):
        require(type(s[k]) is int and s[k] >= 0, "memory accounting")
    require(s["StagedBytes"] in (0, 131072), "unexpected scratch")
    if cell != "target":
        require(not s["StagedBytes"], "bypass allocated scratch")
    elif arm == "F":
        require(s["StagedBytes"] == 131072, "missing page")


def validate(mode, arm, key, s):
    require(mode == "T" and key == "I", "wrong trace")
    verify(s, arm, "target", SIG)


def run(folder, model):
    collect.stable(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    ref = load(HERE, "T.json")
    require(load(folder, "T.json") == ref and probe.sha(folder / "T") == ref["binary_sha256"], "wrong T")
    for cell, (sessions, prefix) in CELLS.items():
        require(
            probe.sha(folder / f"snapshots/{sessions}-{prefix}.bin") == fixture(cell)[0]["file_sha256"],
            "parent changed",
        )
    initial = wait_for_memory()
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            nonlocal initial
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            if event == "ready":
                require(row["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
                initial = row["memory"]
            check(row, initial, collect.settle.AC)
            if event == "rest":
                require(row["memory"]["free_percent"] >= 43, "rest headroom")
            return row["offset"]

        def hold(offset, seconds, event="hold"):
            while True:
                time.sleep(2)
                if save(event) - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial), 30)
        for batch in (1, 2):
            if batch == 2:
                hold(save("rest"), 60, "rest")
            mode = "T" + str(batch)
            print("loading", mode, flush=True)
            save("load", mode=mode, binary=ref["binary_sha256"])
            with worker(folder, model, "T", mode) as child:
                for i, cell in enumerate(cells(batch)):
                    sessions, prefix = CELLS[cell]
                    endpoint, signature = fixture(cell)
                    loaded = child.request("load", sessions=sessions, prefix=prefix, ids=signature["ids"])
                    when = save("ready" if not i else "parent", mode=mode, cell=cell, loaded=loaded)
                    require(loaded == endpoint, "wrong KV")
                    if not i:
                        hold(when, 10)
                    for kind, index, arm in schedule(batch, cell):
                        sample = child.request("decode", arm=arm)
                        save("sample", mode=mode, cell=cell, kind=kind, pair=index, arm=arm, sample=sample)
                        verify(sample, arm, cell, signature)
                    parent = child.request("verify")
                    save("verified", mode=mode, cell=cell, parent=parent)
                    require(parent == endpoint["endpoint"], "changed parent")
                    print("complete", mode, cell, flush=True)
            save("after", mode=mode)


if __name__ == "__main__":
    action, folder = sys.argv[1], Path(sys.argv[2]).resolve()
    if action == "run":
        run(folder, Path(sys.argv[3]).resolve())
    elif action == "observe":
        runtime.observe(folder, Path(sys.argv[3]).resolve(), study=sys.modules[__name__])
    elif action == "extract":
        runtime.extract(folder, study=sys.modules[__name__])
    else:
        raise SystemExit("use run OUT MODEL, observe TRACE_DIR MODEL or extract TRACE_DIR")
