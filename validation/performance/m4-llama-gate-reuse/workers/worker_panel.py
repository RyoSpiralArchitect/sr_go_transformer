# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Collect the two independent panels with immutable snapshots."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from crossover.panel import END, FILES, PARENT, SIG, AC, phase, load, probe, require, wait_for_memory, worker
from hybrid.hybrid_panel import SETS

PANELS = {
    "trace": {"first": ["W"]*13, "second": ["W"]*13},
    "witness": {"counts": ["V"]*7},
    "trial": {name: [s.translate(str.maketrans("BCH", "BEU")) for s in orders]
              for name, orders in SETS.items()},
}


BATTERY = "Now drawing from 'Battery Power'"


def check(row, initial, expected):
    require(expected in (AC, BATTERY) and row["power"] == expected and row["low_power"] == 0, "power drift")
    phase.fixed.check_memory(row["memory"], initial)


def run(folder, model, panel, expected):
    require(panel != "trace" or expected == AC, "trace requires AC")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model/k) == v for k, v in FILES.items()), "model drift")
    initial = wait_for_memory()
    start = time.monotonic_ns()
    with (folder/(panel+".jsonl")).open("x", buffering=1) as out:
        def save(event, **kw):
            power = probe.command("/usr/bin/pmset", "-g", "batt").splitlines()[0]
            mode = re.search(r"(?m)^\s*lowpowermode\s+(\d+)", probe.command("/usr/bin/pmset", "-g"))
            row = dict(event=event, name=name, offset=time.monotonic_ns()-start, memory=probe.memory(),
                       power=power, low_power=int(mode[1]) if mode else None, **kw)
            print(json.dumps(row, separators=(",", ":")), file=out)
            check(row, initial, expected)

        for name, orders in PANELS[panel].items():
            save("before", initial=initial)
            with ExitStack() as stack:
                active = {}
                for arm in orders[0]:
                    manifest = load(folder, arm+".json")
                    ref = load(PARENT if arm == "B" else HERE, arm+".json")
                    require(manifest == ref, "manifest drift")
                    child = stack.enter_context(worker(folder, model, arm, panel+name+arm))
                    active[arm] = child
                    loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                    require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "KV drift")
                save("ready")
                for i, order in enumerate(orders):
                    for arm in order:
                        sample = active[arm].request("decode")
                        save("decode", pair=i, arm=arm, sample=sample)
                        require(sample["signature"] == SIG, "output drift")
                        require(("Trace" in sample) == (arm == "W"), "wrong instrumentation")
                    print(name, i, order, flush=True)
                for child in active.values():
                    require(child.request("verify") == END["endpoint"], "changed parent")
            save("after")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3], BATTERY if sys.argv[4:] == ["--battery"] else AC)
