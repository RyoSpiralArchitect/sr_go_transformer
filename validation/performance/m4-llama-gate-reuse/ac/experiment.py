# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compile disposable Gate/Up variants and collect the AC follow-up."""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from tail.panel import PANELS, PARENT, collect, load, phase, probe, require
from resident import build

SCHEDULE = {
    "ordinary": PANELS["ordinary"],
    "sharing": tuple(x.translate(str.maketrans("AB", "BC")) for x in PANELS["ordinary"]),
    "cpu": ("XY", "XY", "YX", "YX", "XY", "YX", "XY", "XY", "YX"),
}
CALL = "e.parallel(4, 2*b.Gate.Rows*b.Gate.Cols, w.gateUpFn)"
replace = phase.replace


def overlay(src, arm):
    root = src/"cmd/monolith"
    main = root/"monolith.go"
    fixture = root/"fixed_resident_test.go"
    paths = [main]
    code = main.read_text()
    dynamic, clocks = arm in ("C", "Y"), arm in ("X", "Y")
    if dynamic:
        code = replace(code, "type decodeWorkspace struct {", "type decodeWorkspace struct {\n nextTile uint32")
        code = replace(code, CALL, "atomic.StoreUint32(&w.nextTile, 32)\n"+CALL)
        anchor = "tiles := b.Gate.Rows / (4 * 32)"
        code = replace(code, anchor, (HERE/"share.go.txt").read_text()+anchor)
    if clocks:
        extra = root/"thread_clock.go"
        extra.write_bytes((HERE/"cpu.go.txt").read_bytes())
        clock = src/"internal/threadclock/clock.go"
        clock.parent.mkdir(parents=True)
        clock.write_bytes((HERE/"clock.go.txt").read_bytes())
        paths.extend([extra, fixture, clock])
        code = replace(code, "type kernelExecutor struct {", """type kernelExecutor struct {
        stats *workerStats
        grouped bool
        lanes [4]laneTime""")
        code = replace(code, "type decodeWorkspace struct {", "type decodeWorkspace struct {\n assigned [4]int64")
        code = replace(code, "\t\t\tgo e.run()", "\t\t\tgo e.run(i)")
        code = replace(code, "func (e *kernelExecutor) run() {", """func (e *kernelExecutor) run(id int) {
        runtime.LockOSThread()
        defer runtime.UnlockOSThread()""")
        code = replace(code, "job.fn(job.lo, job.hi)", """if e.grouped {
            e.lanes[job.lo].measure(id, job)
        } else { job.fn(job.lo, job.hi) }""")
        code = replace(code, CALL, """w.assigned = [4]int64{}
        e.grouped = e.stats != nil
        """+CALL+"""
        if e.grouped { e.stats.add(&e.lanes, w.assigned) }
        e.grouped = false""")
        if dynamic:
            anchor = "linearQ4Range(&gate, tile, tile+8)"
            code = replace(code, anchor, "w.assigned[lane] += 8\n"+anchor)
        else:
            anchor = "linearQ4Range(&gate, tiles*lo, tiles*hi)"
            code = replace(code, anchor, "w.assigned[lo] = int64(tiles*(hi-lo))\n"+anchor)
        f = replace(fixture.read_text(), "type trialSample struct {", "type trialSample struct {\n Workers [7]workerStats")
        f = replace(f, "start := time.Now()", "r.e.stats = &sample.Workers[step]\n start := time.Now()")
        fixture.write_text(replace(f, "runtime.ReadMemStats(&after)", "r.e.stats = nil\n runtime.ReadMemStats(&after)"))
    main.write_text(code)
    subprocess.run(["gofmt", "-w", *paths], check=True)
    return dict(arm=arm, dynamic=dynamic, thread_clocks=clocks,
                files={path.name: probe.sha(path) for path in paths})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("C", "X", "Y", *SCHEDULE))
    cli.add_argument("folder", type=Path)
    cli.add_argument("--model", type=Path)
    args = cli.parse_args()
    folder, name = args.folder.resolve(), args.action
    if name in SCHEDULE:
        require(args.model is not None, "missing model")
        for point in ("before", "after"):
            power = probe.command("/usr/bin/pmset", "-g", "batt")
            with (folder/f"{name}-{point}").open("x") as f:
                print(power.splitlines()[0], file=f)
            require(power.splitlines()[0] == "Now drawing from 'AC Power'", "AC power required")
            if point == "before":
                collect(folder, args.model.resolve(), name, orders=SCHEDULE[name])
    else:
        build(load(PARENT, "B.json")["revision"], folder, name,
              instrument=lambda src: overlay(src, name), thread_clocks=name in ("X", "Y"))
