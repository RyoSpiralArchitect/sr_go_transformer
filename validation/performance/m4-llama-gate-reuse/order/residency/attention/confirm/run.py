# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Alternate two independent, single-owner binaries on immutable KV parents."""

from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention import panel
from order.residency import paired_loads
from order.panel import check, FILES, load, probe, require, worker, host, wait_for_memory

TARGET = "MF FM MM FM MF FF FM MF MF FM MF FM FF MF FM MM".split()
CONTROL = "FM MF MF FM".split()


def schedule(batch, cell):
    require(batch in (1, 2) and cell in panel.CELLS, "wrong cell")
    pairs = TARGET if cell == "target" else CONTROL
    for i, order in enumerate(("MF", *pairs)):
        if batch == 2:
            order = order.translate(str.maketrans("MF", "FM"))
        for arm in order:
            yield i, arm


def manifests():
    builds = {}
    for a, code in (("M", "A"), ("F", "B")):
        m = load(HERE, a + ".json")
        ref = load(panel.PARENT, code + ".json")
        require(
            all(m[k] == ref[k] for k in ("revision", "go", "sources", "fixture_sha256")), "pinned sources"
        )
        unchanged = m["diagnostic"]["runtime"] == m["sources"]["cmd/monolith/monolith.go"]
        require(unchanged == (a == "M") and bool(m["diagnostic"]["race"]) == (a == "F"), "wrong source")
        previous = load(HERE / "interrupted", a + ".json")
        require(m["diagnostic"]["runtime"] == previous["diagnostic"]["runtime"], "runtime changed")
        require(m["diagnostic"]["mapping"] == probe.sha(HERE / "mapped.go.txt"), "storage drift")
        builds[a] = m
    m, f = builds.values()
    require(m["binary_sha256"] != f["binary_sha256"], "same executable")
    require(
        m["fixture_files"] == f["fixture_files"] and m["diagnostic"]["cpu"] == f["diagnostic"]["cpu"],
        "different fixture",
    )
    return builds


def validate(s, expected):
    require(s["signature"] == expected, "output mismatch")
    require(
        set(s) == {"signature", "CPU", "IO", "ns", "allocations", "bytes", "workspace_bytes"},
        "unexpected instrumentation",
    )
    require(len(s["ns"]) == len(s["CPU"]) == 7 and all(type(t) is int and t > 0 for t in s["ns"]), "elapsed")
    for cpu in s["CPU"]:
        require(len(cpu) == 2 and all(type(t) is int and t >= 0 for t in cpu) and cpu[0] > 0, "CPU clocks")
    require(
        len(s["IO"]) == 7 and all(len(v) == 2 and all(type(t) is int and t >= 0 for t in v) for v in s["IO"]),
        "invalid IO readings",
    )
    for key in ("bytes", "workspace_bytes", "allocations"):
        require(type(s[key]) is int and s[key] >= 0, "memory accounting")


def run(folder, model):
    paired_loads.preflight(folder)
    require(load(HERE.parent, "result.json")["screen"]["FM"]["passed"], "prior screen did not pass")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    builds = manifests()
    for arm, m in builds.items():
        require(
            load(folder, arm + ".json") == m and probe.sha(folder / arm) == m["binary_sha256"], "wrong build"
        )
    for cell, (n, p) in panel.CELLS.items():
        require(
            probe.sha(folder / f"snapshots/{n}-{p}.bin") == panel.fixture(cell)[0]["file_sha256"],
            "bad snapshot",
        )
    initial = wait_for_memory()
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, panel.collect.settle.AC)
            return row["offset"]

        def hold(offset, seconds):
            while True:
                time.sleep(2)
                if save("hold") - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial), 30)
        with ExitStack() as stack:
            private = folder / ".shared-q4"
            private.mkdir(mode=0o700)
            path = private / "values.bin"
            stack.callback(private.rmdir)
            stack.callback(path.unlink, missing_ok=True)
            residents = {}
            for arm, m in builds.items():
                print("loading", arm, flush=True)
                save("load", arm=arm, binary=m["binary_sha256"])
                residents[arm] = stack.enter_context(worker(folder, model, arm, "main-" + arm))
                size = path.stat().st_size
                require(size == 1344 << 20, "mapped storage size")
                if arm == "F":
                    path.unlink()
                hold(save("loaded", arm=arm, packed_bytes=size), 10)
            for batch in (1, 2):
                for cell in panel.cells(batch):
                    n, p = panel.CELLS[cell]
                    endpoint, sig = panel.fixture(cell)

                    def record(event, **fields):
                        save(event, batch=batch, cell=cell, **fields)

                    for arm, child in residents.items():
                        parent = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                        record("parent", arm=arm, loaded=parent)
                        require(parent == endpoint, "wrong KV")
                    for i, arm in schedule(batch, cell):
                        sample = residents[arm].request("decode")
                        record("sample", arm=arm, pair=i, sample=sample)
                        validate(sample, sig)
                    for arm, child in residents.items():
                        parent = child.request("verify")
                        record("verified", arm=arm, parent=parent)
                        require(parent == endpoint["endpoint"], "changed parent")
                    print("complete", batch, cell, flush=True)
        save("after")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
