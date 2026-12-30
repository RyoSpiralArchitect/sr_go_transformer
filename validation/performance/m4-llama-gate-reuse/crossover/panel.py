# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""AC-only panel with two launch directions in each half."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from tail.panel import END, FILES, PARENT, SIG, load, phase, probe, require, wait_for_memory, worker

SETS = ("BHD", "DSB", "BSD", "DHB")
AC = "Now drawing from 'AC Power'"


def schedule(launch):
    a, b, c = launch
    return [launch, a+b+c, b+c+a, c+a+b, a+a, c+b+a, a+c+b, b+a+c, c+c]


def check(env, initial):
    require(env["power"] == AC and env["low_power"] == 0, "AC and normal power mode required")
    phase.fixed.check_memory(env["memory"], initial)


def run(folder, model):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    for arm, ref in (("B", PARENT), ("H", PARENT/"hybrid"), ("S", PARENT/"adaptive")):
        require(load(folder, arm+".json") == load(ref, arm+".json"), "wrong binary manifest")
    require(load(folder, "D.json")["diagnostic"] == load(HERE, "D.json")["diagnostic"], "wrong clocks")
    require(all(probe.sha(model/k) == v for k, v in FILES.items()), "model drift")
    start = time.monotonic_ns()
    initial = wait_for_memory()
    with (folder/"ac.jsonl").open("x", buffering=1) as journal:
        def save(launch, event, **kw):
            power = probe.command("/usr/bin/pmset", "-g", "batt").splitlines()[0]
            mode = re.search(r"(?m)^\s*lowpowermode\s+(\d+)", probe.command("/usr/bin/pmset", "-g"))
            row = dict(launch=launch, event=event, offset=time.monotonic_ns()-start,
                       memory=probe.memory(), power=power, low_power=int(mode[1]) if mode else None, **kw)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial)

        for launch in SETS:
            save(launch, "before", initial=initial)
            print("starting", launch, flush=True)
            with ExitStack() as stack:
                active = {}
                for arm in launch:
                    child = stack.enter_context(worker(folder, model, arm, launch+arm))
                    active[arm] = child
                    loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                    require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "wrong KV")
                save(launch, "ready")
                for i, order in enumerate(schedule(launch)):
                    for pos, arm in enumerate(order):
                        sample = active[arm].request("decode")
                        save(launch, "decode", group=i, pos=pos, arm=arm, sample=sample)
                        require(sample["signature"] == SIG, "output drift")
                        require(("Trace" in sample) == (arm == "D"), "wrong clock arm")
                    print(launch, i, order, flush=True)
                for child in active.values():
                    require(child.request("verify") == END["endpoint"], "changed parent")
            save(launch, "after")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
