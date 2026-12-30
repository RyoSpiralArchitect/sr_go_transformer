# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Inject clocks into a temporary copy of the pinned B sources."""
import argparse
from pathlib import Path
import subprocess
from panel import HERE, PARENT, load, phase, probe
from resident import build


def instrument(src):
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    fixture = root / "fixed_resident_test.go"
    extra = root / "fixed_clock_test.go"
    extra.write_bytes((HERE / "probe.go.txt").read_bytes())
    replace = phase.replace
    code = replace(main.read_text(), "type kernelExecutor struct {", """type kernelExecutor struct {
    clocks [4]laneClock
    timing *stepStats
    grouped bool""")
    code = replace(code, "type kernelJob struct {", "type kernelJob struct {\n slot int")
    code = replace(code, "job.fn(job.lo, job.hi)", """
    if e.timing != nil {
        e.clocks[job.slot].start = time.Now()
        job.fn(job.lo, job.hi)
        e.clocks[job.slot].end = time.Now()
    } else { job.fn(job.lo, job.hi) }""")
    code = replace(code, "for w := 0; w < workers; w++ {\n\t\te.jobs <- kernelJob{lo:", """
    var begin time.Time
    if e.timing != nil { begin = time.Now() }
    for w := 0; w < workers; w++ {
        e.jobs <- kernelJob{slot:w, lo:""")
    code = replace(code, "<-e.completed\n\t}", """<-e.completed
    }
    if e.timing != nil {
        end := time.Now()
        e.timing.All.add(begin, end, e.clocks[:workers])
        if e.grouped { e.timing.Gate.add(begin, end, e.clocks[:workers]) }
    }""")
    anchor = "e.parallel(4, 2*b.Gate.Rows*b.Gate.Cols, w.gateUpFn)"
    main.write_text(replace(code, anchor, "e.grouped = true\n"+anchor+"\ne.grouped = false"))
    code = replace(fixture.read_text(), "type trialSample struct {", """type trialSample struct {
    Stats [7]stepStats
    Noop, Stream int64""")
    code = replace(code, "start := time.Now()", """st := &sample.Stats[step]
    r.e.timing = st
    usage := readUsage()
    start := time.Now()""")
    code = replace(code, "runtime.ReadMemStats(&after)", """endUsage := readUsage()
    r.e.timing = nil
    runtime.ReadMemStats(&after)
    st.finish(usage, endUsage, after.NumGC-before.NumGC)""")
    fixture.write_text(replace(code, "return sample", "sample.Noop, sample.Stream = controls(r.e)\n return sample"))
    subprocess.run(["gofmt", "-w", main, fixture, extra], check=True)
    return {path.name: probe.sha(path) for path in (main, fixture, extra)}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    build(load(PARENT, "B.json")["revision"], cli.parse_args().folder.resolve(), "D", instrument=instrument)
