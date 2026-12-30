# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build a single executable per measurement mode, with all orders selectable."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ac.experiment import CALL, PARENT, build, load, phase, probe, replace

REV = load(PARENT, "B.json")["revision"]
TEST = "cmd/monolith/qwen_qkv_test.go"
TEST_REF = "ee7d6575eafa347bd72592446658fb2d6761ca07"


def overlay(src, mode):
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    fixture = root / "fixed_resident_test.go"
    queue = root / "order_dispatch.go"
    paths = [main, fixture, queue]
    code = replace(
        main.read_text(),
        "type kernelExecutor struct {",
        """type kernelExecutor struct {
    plan *deliveryPlan
    gateIndex int""",
    )
    code = replace(
        code,
        CALL,
        """if e != nil && e.plan != nil && e.workers == 4 &&
            b.Gate.Rows == 8192 && b.Gate.Cols == 3072 {
        e.sendGate(w.gateUpFn)
    } else {
        """
        + CALL
        + """
    }""",
    )
    send = (HERE / "dispatch.go.txt").read_text()
    f = replace(
        fixture.read_text(),
        "type trialRequest struct {",
        "type trialRequest struct {\n Orders [7]deliveryPlan",
    )
    f = replace(f, "type trialResident struct {", "type trialResident struct {\n orders [7]deliveryPlan")
    f = replace(
        f,
        "reply(r.decode(t))",
        """for _, plan := range req.Orders {
        if !plan.valid() { t.Fatal("bad order") }
    }
    r.orders = req.Orders
    reply(r.decode(t))""",
    )
    f = replace(
        f,
        "start := time.Now()",
        """r.e.gateIndex = 0
    r.e.plan = &r.orders[step]
    start := time.Now()""",
    )
    f = replace(
        f,
        "runtime.ReadMemStats(&after)",
        """r.e.plan = nil
    if r.e.gateIndex != 28 { t.Fatal("incomplete Gate/Up plan", r.e.gateIndex) }
    runtime.ReadMemStats(&after)""",
    )
    if mode in ("L", "F"):
        record = root / "order_record.go"
        paths.append(record)
        log = (HERE / "record.go.txt").read_text()
        code = replace(
            code,
            "plan *deliveryPlan",
            """trace *gateTrace
        deliveries [4]delivery
        plan *deliveryPlan""",
        )
        code = replace(code, "type kernelJob struct {", "type kernelJob struct {\n record *delivery")
        code = replace(code, "\t\t\tgo e.run()", "\t\t\tgo e.run(i)")
        code = replace(code, "func (e *kernelExecutor) run() {", "func (e *kernelExecutor) run(id int) {")
        code = replace(
            code,
            "job.fn(job.lo, job.hi)",
            """if job.record != nil {
            job.record.invoke(id, job)
        } else { job.fn(job.lo, job.hi) }""",
        )
        send = replace(send, "package main", 'package main\nimport "time"')
        send = replace(
            send,
            "for _, region := range order {\n\t\tr := int(region)",
            "sent := time.Now()\n for slot, region := range order {\n r := int(region)",
        )
        send = replace(send, "kernelJob{lo:", "kernelJob{record:&e.deliveries[slot], lo:")
        send = replace(send, "e.gateIndex++", "e.collect(sent)\ne.gateIndex++")
        f = replace(f, "type trialSample struct {", "type trialSample struct {\n Trace [7]gateTrace")
        f = replace(f, "r.e.gateIndex = 0", "r.e.trace = &sample.Trace[step]\nr.e.gateIndex = 0")
        f = replace(f, "r.e.plan = nil", "r.e.trace = nil\nr.e.plan = nil")
        if mode == "L":
            clock = src / "internal/threadclock/clock.go"
            clock.parent.mkdir(parents=True)
            clock.write_bytes((PARENT / "ac/clock.go.txt").read_bytes())
            paths.append(clock)
            code = replace(
                code,
                "func (e *kernelExecutor) run(id int) {",
                """func (e *kernelExecutor) run(id int) {
                runtime.LockOSThread()
                defer runtime.UnlockOSThread()""",
            )
            log = replace(
                log,
                'import "time"',
                """import (
                "time"
                "github.com/RyoSpiralArchitect/sr_go_tranformer/internal/threadclock"
            )""",
            )
            log = replace(
                log,
                "job.fn(job.lo, job.hi)",
                """before := threadclock.Now()
                job.fn(job.lo, job.hi)
                after := threadclock.Now()""",
            )
            log = replace(
                log,
                "end := time.Now()",
                """end := time.Now()
                if before < 0 || after < before { panic("thread clock") }
                d.cpu = after - before""",
            )
        record.write_text(log)
    main.write_text(code)
    fixture.write_text(f)
    queue.write_text(send)
    subprocess.run(["gofmt", "-w", *paths], check=True)
    return dict(mode=mode, files={p.name: probe.sha(p) for p in paths})


def race(src, mode, caller=False, shifts=False):
    target = src / TEST
    saved = target.read_bytes()
    source = subprocess.check_output(["git", "show", TEST_REF + ":" + TEST], cwd=PARENT, text=True)
    anchor = "work.projectGroupedGateUp(e, &blocks[pass])"
    text = replace(
        source,
        anchor,
        """var plan deliveryPlan
        for i := range plan { plan[i] = [4]uint8{0,1,2,3} }
        plan[0] = [4]uint8{0,1,1,3}
        if plan.valid() { t.Fatal("duplicate range accepted") }
        plan[0] = [4]uint8{0,1,2,4}
        if plan.valid() { t.Fatal("out of bounds range accepted") }
        plan[0] = [4]uint8{0,1,2,3}
        e.plan = &plan
        TRACE
        for a:=uint8(0); a<4; a++ {
          for b:=uint8(0); b<4; b++ {
            if a==b {continue}
            for c:=uint8(0); c<4; c++ {
              if c==a || c==b {continue}
              plan[0] = [4]uint8{a,b,c,6-a-b-c}
              if !plan.valid() { t.Fatal(plan[0]) }
              e.gateIndex=0
              clear(work.G)
              clear(work.U)
              """
        + anchor
        + """
              if e.gateIndex!=1 { t.Fatal("missed order") }
              for row := range work.G {
                if math.Float32bits(work.G[row]) != math.Float32bits(wantA[row]) ||
                   math.Float32bits(work.U[row]) != math.Float32bits(wantB[row]) {
                    t.Fatalf("wrong row %d for order %v", row,plan[0])
                }
              }
            }
          }
        }
        e.plan=nil""",
    )
    if caller:
        text = replace(text, "TRACE", "TRACE\nfor _,direct := range []bool{false,true} { e.caller = direct")
        text = replace(text, "e.plan=nil", "}\n e.plan=nil")
    if shifts:
        text = replace(text, "TRACE", "TRACE\nfor _,val:=range []int{-1,0,1} { work.shift = val")
        text = replace(text, "e.plan=nil", "}\n e.plan=nil")
    target.write_text(replace(text, "TRACE", "" if mode == "N" else "e.trace = new(gateTrace)"))
    try:
        subprocess.run(
            [
                "go",
                "test",
                "-race",
                "-count=1",
                "-run",
                "Test(Qwen|Llama).*GroupedProjection",
                "./cmd/monolith",
            ],
            cwd=src,
            env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
            check=True,
        )
    finally:
        target.write_bytes(saved)


def checked(src, mode):
    receipt = overlay(src, mode)
    race(src, mode)
    return receipt


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    for arm in "LFN":
        print("building", arm, flush=True)
        build(REV, folder, arm, instrument=lambda src: checked(src, arm), thread_clocks=arm == "L")
