# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Target-only crossover and separate worker probes for #119."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from compare import FILES, ORDERS, load, phase, prior, probe, require, wait_for_memory, worker

PARENT = HERE.parent
END = load(PARENT, "export-1-1024.json")
SIG = next(row["sample"]["signature"] for row in map(json.loads, (PARENT/"journal.jsonl").read_bytes().splitlines())
           if row["sessions"] == 1 and row["prefix"] == 1024)
PAIRS = ORDERS + tuple(order.translate(str.maketrans("AB", "BA")) for order in ORDERS)
PANELS = {"ordinary": ("AB", *PAIRS), "diagnostic": ("D",)*17}


def collect(folder, model, name, *, orders=None):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "M4 required")
    require(all(probe.sha(model/key) == digest for key, digest in FILES.items()), "wrong model")
    if orders is None:
        orders = PANELS[name]
    wait_for_memory()
    with ExitStack() as stack:
        residents = {}
        for arm in orders[0]:
            record = load(folder, arm+".json")
            if arm in "AB":
                require(record == load(PARENT, arm+".json"), "manifest drift")
            else:
                require(record["revision"] == load(PARENT, "B.json")["revision"], "wrong candidate")
            residents[arm] = stack.enter_context(worker(folder, model, arm, name+arm))
        initial = wait_for_memory()
        prior.save(folder/(name+"-memory.json"), initial)
        journal = stack.enter_context((folder/(name+".jsonl")).open("x", buffering=1))
        for child in residents.values():
            loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
            require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "KV drift")
        for pair, order in enumerate(orders):
            for arm in order:
                sample = residents[arm].request("decode")
                memory = probe.memory()
                row = dict(pair=pair, arm=arm, sample=sample, memory=memory)
                print(json.dumps(row, separators=(",", ":")), file=journal)
                phase.fixed.check_memory(memory, initial)
                require(sample["signature"] == SIG, "output drift")
            print(name, pair, order, flush=True)
        for child in residents.values():
            require(child.request("verify") == END["endpoint"], "changed parent")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("panel", choices=PANELS)
    cli.add_argument("folder", type=Path)
    cli.add_argument("model", type=Path)
    args = cli.parse_args()
    collect(args.folder.resolve(), args.model.resolve(), args.panel)
