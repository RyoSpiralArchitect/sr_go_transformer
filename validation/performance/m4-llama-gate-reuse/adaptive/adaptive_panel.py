# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build uninstrumented S and count actual handoffs only in W."""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from hybrid.hybrid_panel import AC, BATTERY, SETS, CALL, PARENT, build, collect, load, probe, replace, require

ORDERS = {key: [s.translate(str.maketrans("BCH", "BHS")) for s in orders]
          for key, orders in SETS.items()}
ORDERS["witness"] = ["W"] * 13


def overlay(src, witness=False):
    root = src/"cmd/monolith"
    main = root/"monolith.go"
    files = [main]
    code = replace(main.read_text(), "type decodeWorkspace struct {",
                   "type decodeWorkspace struct {\n tailState [4]uint32")
    code = replace(code, CALL, "clear(w.tailState[:])\n"+CALL)
    anchor = "tiles := b.Gate.Rows / (4 * 32)"
    code = replace(code, anchor, (HERE/"handoff.go.txt").read_text()+anchor)
    if witness:
        fixture = root/"fixed_resident_test.go"
        files.append(fixture)
        code = replace(code, "type kernelExecutor struct {",
                       "type kernelExecutor struct {\n activity *[3]int")
        code = replace(code, CALL, CALL+"""
        if e.activity != nil {
            moved := 0
            for _, state := range w.tailState {
                if state == 2 { moved++ } else if state != 1 { panic("unclaimed tail") }
            }
            e.activity[0]++
            if moved != 0 { e.activity[1]++ }
            e.activity[2] += moved
        }""")
        f = replace(fixture.read_text(), "type trialSample struct {",
                    "type trialSample struct {\n Activity [7][3]int")
        f = replace(f, "start := time.Now()", "r.e.activity = &sample.Activity[step]\n start := time.Now()")
        fixture.write_text(replace(f, "runtime.ReadMemStats(&after)",
                                   "r.e.activity = nil\n runtime.ReadMemStats(&after)"))
    main.write_text(code)
    subprocess.run(["gofmt", "-w", *files], check=True)
    return dict(arm="W" if witness else "S", fragment=probe.sha(HERE/"handoff.go.txt"),
                files={path.name: probe.sha(path) for path in files})


def measure(folder, model):
    require(load(folder, "H.json") == load(PARENT/"hybrid", "H.json"), "wrong hybrid")
    for arm in "SW":
        manifest = load(folder, arm+".json")["diagnostic"]
        require(manifest["arm"] == arm and manifest["fragment"] == probe.sha(HERE/"handoff.go.txt"),
                "adaptive manifest drift")
    power = None
    for name, orders in ORDERS.items():
        for point in ("before", "after"):
            current = probe.command("/usr/bin/pmset", "-g", "batt").splitlines()[0]
            with (folder/f"{name}-{point}").open("x") as f:
                print(current, file=f)
            if power is None:
                power = current
            require(current == power and power in (AC, BATTERY), "power changed")
            if point == "before":
                collect(folder, model, name, orders=orders)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    folder = args.folder.resolve()
    if args.model:
        measure(folder, args.model.resolve())
    else:
        for arm in "SW":
            build(load(PARENT, "B.json")["revision"], folder, arm,
                  instrument=lambda src: overlay(src, arm == "W"))
