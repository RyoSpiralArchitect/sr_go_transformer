# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Alternate the two private Go executables without concurrent residents."""

import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from order.residency.attention.confirm import audit
from order.residency import collect
from order.panel import FILES, check, host, load, probe, require, worker

HERE = Path(__file__).resolve().parent
ORDERS = ("MF", "FM", "FM", "MF", "FM", "MF", "MF", "FM")
panel = audit.panel


def schedule():
    for index, order in enumerate(ORDERS):
        for arm in order:
            yield dict(batch=1 + index // 4, pair=index + 1, arm=arm)


def count(cell):
    return 4 if cell == "target" else 2


def preflight(folder):
    collect.stable(folder)
    return json.loads((folder / "settle.jsonl").read_text().splitlines()[-1])["memory"]


def run(folder, model):
    initial = preflight(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == digest for name, digest in FILES.items()), "model drift")
    builds = audit.originals()
    for arm, m in builds.items():
        require(load(folder, arm + ".json") == m and probe.sha(folder / arm) == m["binary_sha256"], "binary")
    for cell, (n, p) in panel.CELLS.items():
        require(probe.sha(folder / f"snapshots/{n}-{p}.bin") == panel.fixture(cell)[0]["file_sha256"], "KV")
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, collect.settle.AC)
            return row

        save("before", initial=initial)
        for meta in schedule():
            arm = meta["arm"]
            label = str(meta["pair"]) + arm
            limit = time.monotonic_ns() + 60_000_000_000
            while save("memory", **meta)["memory"]["free_percent"] < 43:
                require(time.monotonic_ns() + 2_000_000_000 < limit, "headroom timeout")
                time.sleep(2)
            launch = save("load", **meta, binary=builds[arm]["binary_sha256"])
            require(launch["memory"]["free_percent"] >= 43 and time.monotonic_ns() < limit, "headroom lost")
            with worker(folder, model, arm, label) as child:
                save("loaded", **meta)
                for cell in panel.cells(meta["batch"]):
                    n, p = panel.CELLS[cell]
                    endpoint, sig = panel.fixture(cell)
                    loaded = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                    save("parent", **meta, cell=cell, loaded=loaded)
                    require(loaded == endpoint, "wrong KV parent")
                    for i in range(count(cell)):
                        sample = child.request("decode")
                        save("sample", **meta, cell=cell, index=i, sample=sample)
                        audit.private_sample(sample, sig)
                    parent = child.request("verify")
                    save("verified", **meta, cell=cell, parent=parent)
                    require(parent == endpoint["endpoint"], "mutated KV parent")
            row = save("stopped", **meta)
            print("finished", label, row["memory"], flush=True)
        save("after")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
