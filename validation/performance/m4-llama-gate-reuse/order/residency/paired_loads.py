# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Keep one resident for the two passes of each mode."""

from pathlib import Path
import json
import sys
import time

if __package__:
    from . import collect, restart
else:
    import collect
    import restart
from order.panel import check, END, FILES, SIG, host, load, probe, require, wait_for_memory, worker

HERE = collect.HERE


def preflight(folder):
    collect.stable(folder)
    window = [json.loads(v) for v in (folder / "settle.jsonl").read_text().splitlines()][-13:]
    require(restart.ready(window), "restart preflight")


def run(folder, model):
    preflight(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    require(probe.sha(folder / "snapshots/1-1024.bin") == END["file_sha256"], "snapshot changed")
    for mode in "TG":
        ref = load(HERE, mode + ".json")
        require(
            load(folder, mode + ".json") == ref and probe.sha(folder / mode) == ref["binary_sha256"],
            "build changed",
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

        def hold(offset, seconds, event):
            while True:
                time.sleep(2)
                if save(event) - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial), 30, "hold")
        for mode in "TG":
            if mode == "G":
                hold(save("rest"), 60, "rest")
            print("loading", mode, flush=True)
            save("load", mode=mode, binary=load(HERE, mode + ".json")["binary_sha256"])
            with worker(folder, model, mode, mode) as child:
                loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "KV drift")
                hold(save("ready", mode=mode, loaded=loaded), 10, "hold")
                for tag in (mode + "1", mode + "2"):
                    for kind, i, arm, key in collect.schedule(tag):
                        s = child.request("decode", arm=arm)
                        save("sample", run=tag, kind=kind, pair=i, arm=arm, key=key, sample=s)
                        collect.validate(mode, arm, key, s)
                    parent = child.request("verify")
                    save("verified", run=tag, parent=parent)
                    require(parent == END["endpoint"], "mutated parent")
                    print("complete", tag, flush=True)
            save("after", mode=mode)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
