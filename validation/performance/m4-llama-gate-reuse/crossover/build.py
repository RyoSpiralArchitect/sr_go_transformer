# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build the disposable locked-thread diagnostic and exercise real callbacks."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ac.experiment import CALL, PARENT, build, load, phase, probe, replace


def overlay(src):
    root = src/"cmd/monolith"
    main = root/"monolith.go"
    fixture = root/"fixed_resident_test.go"
    clock = src/"internal/threadclock/clock.go"
    clock.parent.mkdir(parents=True)
    clock.write_bytes((PARENT/"ac/clock.go.txt").read_bytes())
    extra = root/"critical_path.go"
    extra.write_bytes((HERE/"path.go.txt").read_bytes())
    body = replace(main.read_text(), "type kernelExecutor struct {", """type kernelExecutor struct {
        trace *traceStep
        gate bool
        lanes [4]callback""")
    body = replace(body, "type kernelJob struct {", "type kernelJob struct {\n lane *callback")
    body = replace(body, "func (e *kernelExecutor) run() {", """func (e *kernelExecutor) run() {
        runtime.LockOSThread()
        defer runtime.UnlockOSThread()""")
    body = replace(body, "job.fn(job.lo, job.hi)", """if job.lane != nil {
        job.lane.measure(job)
    } else { job.fn(job.lo, job.hi) }""")
    body = replace(body, CALL, "e.gate = true\n"+CALL+"\ne.gate = false")
    body = replace(body, "for w := 0; w < workers; w++ {\n\t\te.jobs <- kernelJob{lo:", """var begin time.Time
    if e.trace != nil { begin = time.Now() }
    for w := 0; w < workers; w++ {
        var lane *callback
        if e.trace != nil { lane = &e.lanes[w] }
        e.jobs <- kernelJob{lane:lane, lo:""")
    main.write_text(replace(body, "<-e.completed\n\t}", """<-e.completed
    }
    if e.trace != nil {
        end := time.Now()
        s := &e.trace.Other
        if e.gate { s = &e.trace.Gate }
        s.add(begin, end, e.lanes[:workers])
    }"""))
    f = replace(fixture.read_text(), "type trialSample struct {", "type trialSample struct {\n Trace [7]traceStep")
    f = replace(f, "start := time.Now()", "r.e.trace = &sample.Trace[step]\n start := time.Now()")
    fixture.write_text(replace(f, "runtime.ReadMemStats(&after)", "r.e.trace = nil\n runtime.ReadMemStats(&after)"))
    paths = [main, fixture, extra, clock]
    subprocess.run(["gofmt", "-w", *paths], check=True)
    return {p.name: probe.sha(p) for p in paths}


if __name__ == "__main__":
    revision = load(PARENT, "B.json")["revision"]
    folder = Path(sys.argv[1]).resolve()

    def checked(src):
        digests = overlay(src)
        target = "cmd/monolith/qwen_qkv_test.go"
        test = subprocess.check_output(["git", "show", "3acd721a3fae5410d8a24febb9f418a83f9bc470:"+target],
                                       cwd=PARENT, text=True)
        anchor = "work.projectGroupedGateUp(e, &blocks[pass])"
        saved = (src/target).read_bytes()
        (src/target).write_text(replace(test, anchor, """var trace traceStep
        e.trace = &trace
        """+anchor+"""
        e.trace = nil
        if trace.Gate.Calls != 1 || trace.Gate.Jobs != 4 || trace.Gate.CPU <= 0 ||
            trace.Gate.AllCPU < trace.Gate.CPU || trace.Other.Calls != 0 {
            t.Fatal("incorrect critical path", trace)
        }"""))
        subprocess.run(["go", "test", "-race", "-count=3", "-run", "Test(Qwen|Llama).*GroupedProjection",
                        "./cmd/monolith"], cwd=src, env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
                       check=True)
        (src/target).write_bytes(saved)
        return digests

    build(revision, folder, "D", instrument=checked, thread_clocks=True)
