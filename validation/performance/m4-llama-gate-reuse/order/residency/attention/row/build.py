# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage a single matched replay binary or a hook-free candidate."""

from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.confirm import direct
from order.residency import build as trial
from resident import build, probe, require

replace = trial.replace
ARMS = "FRBD"
SCRATCH = dict(F=131072, R=4096, B=0, D=0)


def attention(source):
    """Keep the original page kernels, visiting a pending half row last."""
    start = source.index("func attendSharedKV[")
    end = source.index("\n}\n", start)
    old = source[start:end]
    header, body = old.split("\n", 1)
    dispatch = (
        header
        + """
    attendSharedKVRows(q,out,scores,cache,layer,head,pageData,[]uint16(nil),[]uint16(nil))
}

// A pending row is local to one three-query FP16 group. Its last score
// participates in the same softmax and its value is accumulated last.
"""
    )
    header = replace(header, "S attentionScoreGroup]", "S attentionScoreGroup,H attentionKVWord]")
    header = replace(header, "attendSharedKV[", "attendSharedKVRows[")
    header = replace(header, "[]T) {", "[]T, pendingK,pendingV []H) {")
    body = replace(
        body,
        "length := len(s0)",
        """length := len(s0)
    if pendingK != nil {
        if len(scores)!=3 { panic("pending row requires three query heads") }
        length--
    }""",
    )
    body = replace(
        body,
        "attentionProbabilities(s0)",
        """if pendingK!=nil {
        k:=(*[hd]H)(pendingK)
        var d0,d1,d2 float32
        for j,word:=range k {
            value:=fromF16(uint16(word))
            d0+=q0[j]*value
            d1+=q1[j]*value
            d2+=q2[j]*value
        }
        s0[length],s1[length],s2[length]=d0*scale,d1*scale,d2*scale
    }
    attentionProbabilities(s0)""",
    )
    body += """
    if pendingK!=nil {
        v:=(*[hd]H)(pendingV)
        p0,p1,p2:=s0[length],s1[length],s2[length]
        for j,word:=range v {
            value:=fromF16(uint16(word))
            o0[j]+=p0*value
            o1[j]+=p1*value
            o2[j]+=p2*value
        }
    }"""
    return replace(source, old, dispatch + header + "\n" + body)


def lane(arm):
    require(arm in ("R", "B", "D"), "unknown candidate")
    src = (HERE / "lane.go.txt").read_text()
    code = src[src.index("// Finish the same") :]
    if arm == "R":
        return code
    code = replace(code, "\n\t\tw.tailPage = make([]uint16, 2*1024)", "")
    store = "copy(keys, w.tailPage[:1024])\n\tcopy(values, w.tailPage[1024:])"
    span = "keys, values := w.tailPage[off:off+laneKVWidth], w.tailPage[1024+off:1024+off+laneKVWidth]"
    if arm == "B":
        code = replace(
            code,
            store,
            """for i := range keys {
            keys[i],values[i] = uint16(w.G[i]),uint16(w.G[1024+i])
        }""",
        )
        return replace(
            code,
            span,
            """// Gate is overwritten after the join. Every 16-bit code
            // fits exactly in float32, including the sign of negative zero.
            keys,values:=w.G[off:off+laneKVWidth],w.G[1024+off:1024+off+laneKVWidth]""",
        )
    code = replace(
        code,
        store,
        """for i := range keys {
        keys[i],values[i] = toF16(w.K[i]),toF16(w.V[i])
    }""",
    )
    return replace(
        code,
        "off := lane * laneKVWidth\n\t\t" + span,
        """var row [2*laneKVWidth]uint16
            keys,values:=row[:laneKVWidth],row[laneKVWidth:]""",
    )


def candidate(source, arm):
    """One direct choice. The test binary below also includes F and a selector."""
    code = direct.direct(source)
    if arm == "F":
        return code
    start = code.index("// Reuse the current layer's page layout")
    end = code.index("\n}\n", code.index("func (w *decodeWorkspace) projectAndAttendRange(", start)) + 3
    code = code[:start] + lane(arm) + code[end:]
    if arm != "R":
        code = replace(code, "tailPage []uint16", "")
    code = replace(code, "pagePlane   = pageTokens * 1024", "")
    code = replace(code, "w.projectAndAttend(executor", "w.projectAndAttendRow(executor")
    return attention(code)


def matched(source):
    # The only selection in the hot path is at the layer boundary. Never
    # retain a method value bound to another arm's decodeWorkspace.
    code = attention(direct.direct(source))
    code = replace(
        code, "type kernelExecutor struct {", "type kernelExecutor struct { arm string\n dispatches int"
    )
    code = replace(
        code,
        "func newKernelExecutor(workers int) *kernelExecutor {",
        """
    func newKernelExecutor(workers int) *kernelExecutor {return newResidencyExecutor(workers,"F")}
    func newResidencyExecutor(workers int, arm string) *kernelExecutor {
        switch arm {case "F","R","B","D": default: panic("unknown row arm")}""",
    )
    code = replace(
        code, "e := &kernelExecutor{workers: workers}", "e := &kernelExecutor{workers:workers,arm:arm}"
    )
    send = code.index("e.jobs <- kernelJob{lo: n * w")
    at = code.rindex("for w := 0; w < workers; w++ {", 0, send)
    code = code[:at] + "e.dispatches++\n" + code[at:]
    code = replace(code, "w.projectAndAttend(executor", "w.projectSelected(executor")
    code += """
func(w *decodeWorkspace) projectSelected(e *kernelExecutor,b *Block,l int,p inferenceAttentionPlan) error {
    switch e.arm {
    case "F": return w.projectAndAttend(e,b,l,p)
    case "R": return w.projectAndAttendRow(e,b,l,p)
    case "B": return w.projectAndAttendBorrow(e,b,l,p)
    case "D": return w.projectAndAttendLocal(e,b,l,p)
    }
    panic("bad row arm")
}
""" + lane("R")
    for arm, name in (("B", "Borrow"), ("D", "Local")):
        text = lane(arm)
        code += "\n" + text[: text.index("// A three-query")].replace(
            "projectAndAttendRow", "projectAndAttend" + name
        )
    return code


def fixture(code):
    # One workspace per arm and cell. Cached method values point to that
    # workspace for the full lifetime of the cell.
    code = replace(
        code,
        "type trialResident struct {",
        """type trialResident struct {
        byArm map[string]*decodeWorkspace""",
    )
    code = replace(
        code,
        "reply(r.decode(t))",
        """r.e.close()
        r.e = newResidencyExecutor(4, req.Arm)
        reply(r.decode(t))""",
    )
    code = replace(
        code,
        "defer e.close()\n\tr := trialResident{m: m, e: e}",
        "r := trialResident{m: m, e: e}\n defer func(){r.e.close()}()",
    )
    code = replace(code, "type trialRequest struct {", "type trialRequest struct {\n Arm string")
    code = replace(
        code,
        "type trialSample struct {",
        """type trialSample struct {
        Arm string
        Calls [7]int
        CPU [7][2]int64
        StagedBytes int""",
    )
    code = replace(
        code,
        "var sample trialSample",
        """var sample trialSample
        sample.Arm = r.e.arm
        if r.byArm==nil {r.byArm=make(map[string]*decodeWorkspace)}
        w:=r.byArm[r.e.arm]
        if w==nil { w=&decodeWorkspace{}; r.byArm[r.e.arm]=w }""",
    )
    code = replace(code, "r.e, &r.work)", "r.e, w)")
    code = replace(
        code,
        "sample.Workspace = r.work.floatBytes()",
        "sample.Workspace = w.floatBytes()\n sample.StagedBytes=2*cap(w.tailPage)",
    )
    code = replace(
        code, "start := time.Now()", "r.e.dispatches=0\n cpuStart:=residentCPU()\n start := time.Now()"
    )
    return replace(
        code,
        "runtime.ReadMemStats(&after)",
        """cpuEnd:=residentCPU()
        sample.Calls[step]=r.e.dispatches
        for j:=range cpuEnd { sample.CPU[step][j]=cpuEnd[j]-cpuStart[j] }
        runtime.ReadMemStats(&after)""",
    )


def stage(src):
    root = src / "cmd/monolith"
    main, test, cpu = (root / f for f in ("monolith.go", "fixed_resident_test.go", "residency_cpu_test.go"))
    main.write_text(matched(main.read_text()))
    file = fixture(test.read_text())
    file = replace(file, 'case "load":', 'case "load":\n r.byArm=nil')
    test.write_text(file)
    cpu.write_text(trial.fragment("cpu"))
    subprocess.run(["gofmt", "-w", main, test, cpu], check=True)
    return dict(runtime=probe.sha(main), cpu=probe.sha(cpu), protocol=probe.sha(HERE / "protocol.md"))


def single(src):
    record = stage(src)
    test = src / "cmd/monolith/fixed_resident_test.go"
    code = replace(test.read_text(), "import (", 'import (\n "runtime/debug"')
    code = replace(
        code,
        'reply(map[string]any{"ready": true',
        'debug.FreeOSMemory()\n reply(map[string]any{"ready": true',
    )
    code = replace(
        code,
        "reply(state.load(t, &r, req))",
        "parent:=state.load(t,&r,req)\n debug.FreeOSMemory()\n reply(parent)",
    )
    test.write_text(code)
    subprocess.run(["gofmt", "-w", test], check=True)
    return dict(**record, single=probe.sha(HERE / "single.md"))


if __name__ == "__main__":
    mode = sys.argv[2] if len(sys.argv) > 2 else "S"
    build(trial.REV, Path(sys.argv[1]).resolve(), mode, instrument={"S": single, "T": stage}[mode])
