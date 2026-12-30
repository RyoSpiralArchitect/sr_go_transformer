# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build the disposable hybrid and run two balanced three-way crossovers."""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ac.experiment import CALL, PARENT, build, collect, load, probe, replace, require

FIRST = "BCH BCH CHB HBC BB BHC HCB CBH CC CBH HCB BHC HH HBC CHB BCH".split()
SETS = {"forward": FIRST, "reverse": [s[::-1] for s in FIRST]}
AC = "Now drawing from 'AC Power'"


BATTERY = "Now drawing from 'Battery Power'"


def overlay(src):
    main = src/"cmd/monolith/monolith.go"
    code = replace(main.read_text(), "type decodeWorkspace struct {",
                   "type decodeWorkspace struct {\n nextTile uint32")
    code = replace(code, CALL, "atomic.StoreUint32(&w.nextTile, 192)\n"+CALL)
    anchor = "tiles := b.Gate.Rows / (4 * 32)"
    main.write_text(replace(code, anchor, (HERE/"share.go.txt").read_text()+anchor))
    subprocess.run(["gofmt", "-w", main], check=True)
    return dict(arm="H", source=probe.sha(main), fragment=probe.sha(HERE/"share.go.txt"))


def run(folder, model, name, expected_power=AC):
    require(load(folder, "C.json") == load(PARENT/"ac", "C.json"), "wrong dynamic reference")
    require(load(folder, "H.json")["diagnostic"]["fragment"] == probe.sha(HERE/"share.go.txt"),
            "hybrid source mismatch")
    for point in ("before", "after"):
        power = probe.command("/usr/bin/pmset", "-g", "batt").splitlines()[0]
        with (folder/(name+"-"+point)).open("x") as out:
            print(power, file=out)
        require(power == expected_power, "power changed")
        if point == "before":
            collect(folder, model, name, orders=SETS[name])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--battery", action="store_true", help="descriptive comparison only")
    args = cli.parse_args()
    folder = args.folder.resolve()
    if args.model is None:
        build(load(PARENT, "B.json")["revision"], folder, "H", instrument=overlay)
    else:
        for name in SETS:
            run(folder, args.model.resolve(), name, BATTERY if args.battery else AC)
