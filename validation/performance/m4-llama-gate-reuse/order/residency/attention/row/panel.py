# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A new complete panel with a single model resident at a time."""

import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention import panel as previous
from order.residency.attention.row.build import ARMS, SCRATCH
from order.residency import collect, restart
from order.panel import check, FILES, load, probe, require, worker, host, wait_for_memory


def schedule(batch, cell):
    for kind, pair, old in previous.schedule(batch, cell):
        yield kind, pair, ARMS[previous.ARMS.index(old)]


def verify(s, arm, cell, signature):
    require(s["signature"] == signature, "output drift")
    require("Trace" not in s and s["Arm"] == arm and arm in tuple(ARMS), "wrong route or probes")
    require(s["Calls"] == [113 if cell == "target" else 225] * 7, "dispatch count drift")
    require(len(s["ns"]) == len(s["CPU"]) == 7 and all(type(n) is int and n > 0 for n in s["ns"]), "time")
    for cpu in s["CPU"]:
        require(len(cpu) == 2 and all(type(t) is int and t >= 0 for t in cpu) and cpu[0] > 0, "CPU time")
    for k in ("workspace_bytes", "allocations", "bytes", "StagedBytes"):
        require(type(s[k]) is int and s[k] >= 0, "memory accounting")
    require(s["StagedBytes"] == (SCRATCH[arm] if cell == "target" else 0), "scratch lifetime")


def stable(folder):
    collect.stable(folder)
    window = [json.loads(row) for row in (folder / "settle.jsonl").read_text().splitlines()][-13:]
    require(restart.ready(window), "60 seconds at 50% headroom required")
    return window[-1]["memory"]


def run(folder, model):
    last = stable(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    ref = load(HERE, "S.json")
    require(ref["diagnostic"]["single"] == probe.sha(HERE / "single.md"), "single-load protocol drift")
    require(ref["diagnostic"]["runtime"] == load(HERE, "T.json")["diagnostic"]["runtime"], "runtime drift")
    require(ref["diagnostic"]["protocol"] == probe.sha(HERE / "protocol.md"), "protocol drift")
    require(load(folder, "S.json") == ref and probe.sha(folder / "S") == ref["binary_sha256"], "wrong S")
    for cell, (sessions, prefix) in previous.CELLS.items():
        require(
            probe.sha(folder / f"snapshots/{sessions}-{prefix}.bin")
            == previous.fixture(cell)[0]["file_sha256"],
            "parent changed",
        )
    initial = wait_for_memory()
    require(initial["swapouts"] == last["swapouts"], "swap since preflight")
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
            return row["offset"]

        def hold(offset, seconds, event="hold"):
            while True:
                time.sleep(2)
                if save(event) - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial), 30)
        print("loading S", flush=True)
        save("load", mode="S", binary=ref["binary_sha256"])
        with worker(folder, model, "S", "single") as child:
            for batch in (1, 2):
                mode = "T" + str(batch)
                for i, cell in enumerate(previous.cells(batch)):
                    sessions, prefix = previous.CELLS[cell]
                    endpoint, signature = previous.fixture(cell)
                    loaded = child.request("load", sessions=sessions, prefix=prefix, ids=signature["ids"])
                    when = save(
                        "ready" if batch == 1 and not i else "parent", mode=mode, cell=cell, loaded=loaded
                    )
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
        save("after", mode="S")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
