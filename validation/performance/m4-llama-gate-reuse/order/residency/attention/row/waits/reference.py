# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Observe the unmodified F and Z binaries in separate resident processes."""

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import shutil
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.channels.runtime.observe import TraceResident
from order.residency.attention.row import pair, panel
from order.panel import check, FILES, host, probe, require

fixture = panel.previous.fixture
AC = panel.collect.settle.AC


def preflight(folder, model, cells):
    initial = panel.stable(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "CPU")
    require(shutil.disk_usage(folder).free >= 4 << 30, "disk headroom")
    require(all(probe.sha(model / n) == h for n, h in FILES.items()), "model drift")
    for cell in cells:
        n, p = panel.previous.CELLS[cell]
        require(
            probe.sha(folder / f"snapshots/{n}-{p}.bin") == fixture(cell)[0]["file_sha256"], "parent drift"
        )
    return initial


class Recorder:
    def __init__(self, path, initial):
        self.initial = initial
        self.start = time.monotonic_ns()
        self.log = path.open("x", buffering=1)

    def save(self, event, **fields):
        # Additional host context on new collections, outside resident timings.
        fields.setdefault("load_one", os.getloadavg()[0])
        row = dict(event=event, offset=time.monotonic_ns() - self.start, **host(), **fields)
        print(json.dumps(row, separators=(",", ":")), file=self.log)
        check(row, self.initial, AC)
        self.last = row
        return row["offset"]

    def hold(self, start, seconds):
        while True:
            time.sleep(2)
            if self.save("hold") - start >= seconds * 1_000_000_000:
                return


@contextmanager
def mapped(folder):
    with ExitStack() as stack:
        private = folder / ".shared-q4"
        private.mkdir(mode=0o700)
        path = private / "values.bin"
        stack.callback(private.rmdir)
        stack.callback(path.unlink, missing_ok=True)
        yield path


def hello(child):
    value = child.receive(240)
    require(
        value["shape"] == [28, 3072, 24, 8, 128]
        and value["workers"] == 4
        and value["format"] == "f16"
        and not value["instrumented"],
        "wrong resident",
    )


def modes(arm):
    require(arm in ("F", "Z"), "unknown reference")
    return ("dual", "target") if arm == "Z" else ("target", "dual")


def observe(folder, model, arm):
    cells = modes(arm)
    manifest = pair.manifests("Z")[arm]
    require(
        probe.sha(folder / "T") == manifest["binary_sha256"]
        and probe.command("go", "version") == manifest["go"],
        "wrong binary",
    )
    initial = preflight(folder, model, cells)
    r = Recorder(folder / "journal.jsonl", initial)
    with r.log:
        r.hold(r.save("before", initial=initial, protocol=probe.sha(HERE / "reference.md")), 30)
        r.save("load", arm=arm, binary=manifest["binary_sha256"])
        print("loading", arm, flush=True)
        with mapped(folder) as path, (folder / "trace.log").open("xb") as log:
            child = TraceResident(folder, model, log)
            try:
                hello(child)
                size = path.stat().st_size
                require(size == 1344 << 20, "packed size")
                path.unlink()
                r.hold(r.save("loaded", arm=arm, packed_bytes=size), 10)
                for cell in cells:
                    n, p = panel.previous.CELLS[cell]
                    endpoint, sig = fixture(cell)
                    value = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                    r.save("parent", cell=cell, loaded=value)
                    require(value == endpoint, "wrong snapshot")
                    for i in range(4):
                        s = child.request("decode")
                        r.save("sample", cell=cell, repeat=i, sample=s)
                        pair.original.validate(s, sig)
                    value = child.request("verify")
                    r.save("verified", cell=cell, parent=value)
                    require(value == endpoint["endpoint"], "changed KV")
                    print("verified", arm, cell, flush=True)
                require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "trace exit")
            finally:
                child.stop()
        r.save("after", trace_sha256=probe.sha(folder / "runtime.trace"))


if __name__ == "__main__":
    observe(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3])
