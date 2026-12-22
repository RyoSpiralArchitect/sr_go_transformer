# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Enable Go's test trace on the same T executable. The raw trace stays private."""
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from order.channels import notify, settle
from order.panel import check, END, FILES, SIG, host, load, probe, require, wait_for_memory
from resident import prior

ORDERS = ("QSDP", "QSDP", "PDSQ")


class TraceResident(prior.Resident):
    def __init__(self, folder, model, log):
        env = dict(
            probe.isolated_go_environment(),
            MONOLITH_RESIDENT_MODEL=str(model),
            MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),
            MONOLITH_FIXED_SNAPSHOTS=str(folder / "snapshots"),
        )
        target = folder / "runtime.trace"
        require(not target.exists(), "trace exists")
        self.proc = subprocess.Popen(
            [
                folder / "T",
                "-test.run=^TestHFResidentHeadPerf$",
                "-test.timeout=0",
                "-test.trace=" + str(target),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            env=env,
        )
        self.diagnostic = log
        self.buffer = b""


def sequence():
    for batch, order in enumerate(ORDERS):
        for arm in order:
            yield batch, arm


def collect(folder, model):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    require(probe.command("go", "version") == load(HERE.parent, "T.json")["go"], "trace toolchain")
    sha = probe.sha(folder / "T")
    require(sha == load(HERE.parent, "T.json")["binary_sha256"], "wrong T executable")
    require(
        settle.ready([json.loads(r) for r in (folder / "settle.jsonl").read_text().splitlines()][-13:]),
        "missing stable window",
    )
    initial = wait_for_memory()
    start = time.monotonic_ns()
    with (folder / "trace-run.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            nonlocal initial
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            if event == "ready":
                require(row["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
                initial = row["memory"]
            check(row, initial, settle.AC)
            return row["offset"]

        def hold(offset, seconds):
            while True:
                time.sleep(2)
                if save("hold") - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial, binary=sha), 30)
        save("load")
        print("loading traced resident", flush=True)
        with (folder / "trace.log").open("xb") as log:
            child = TraceResident(folder, model, log)
            try:
                hello = child.receive(240)
                require(
                    hello["shape"] == [28, 3072, 24, 8, 128]
                    and hello["workers"] == 4
                    and hello["format"] == "f16"
                    and not hello["instrumented"],
                    "wrong resident",
                )
                loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "KV drift")
                hold(save("ready", loaded=loaded), 10)
                for batch, arm in sequence():
                    s = child.request("decode", **notify.request(arm, "I"))
                    save("sample", batch=batch, arm=arm, sample=s)
                    notify.validate("T", arm, "I", s)
                parent = child.request("verify")
                require(parent == END["endpoint"], "changed parent")
                require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "trace exit")
            finally:
                child.stop()
        save("after", parent=parent, trace_sha256=probe.sha(folder / "runtime.trace"))


if __name__ == "__main__":
    collect(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
