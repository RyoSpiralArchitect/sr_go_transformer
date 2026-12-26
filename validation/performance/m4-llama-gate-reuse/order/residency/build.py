# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build a matched diagnostic and ordinary executor in disposable source trees."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from prepare import REV, build, probe, replace


def fragment(name):
    return (HERE / (name + ".go.txt")).read_text()


def checks(src):
    path = src / "cmd/monolith/residency_checks_test.go"
    path.write_text(fragment("checks"))
    try:
        subprocess.run(["gofmt", "-w", path], check=True)
        subprocess.run(
            [
                "go", "test", "-race", "-count=1", "-timeout=180s", "-run",
                "^Test(Residence.*|KernelExecutor.*|WorkerLinearSteadyAllocation|(Qwen|Llama).*GroupedProjection)$",
                "./cmd/monolith",
            ],
            cwd=src, env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"), check=True,
        )
        return probe.sha(path)
    finally:
        path.unlink()


def instrument(src, mode):
    if mode not in ("T", "G"):
        raise ValueError(mode)
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    fixture = root / "fixed_resident_test.go"
    extra = root / "residency.go"
    cpu = root / "residency_cpu_test.go"
    files = [main, fixture, extra, cpu]
    go = main.read_text()
    a = go.index("func newKernelExecutor(workers int)")
    b = go.index("func (e *kernelExecutor) run()", a)
    go = go[:a] + 'func newKernelExecutor(n int) *kernelExecutor { return newResidencyExecutor(n,"A") }\n' + go[b:]
    go = replace(go, "type kernelExecutor struct {", "type kernelExecutor struct {\n arm string\n chain bool")
    go = replace(go, "type decodeWorkspace struct {", "type decodeWorkspace struct {\n llamaFn func(int,int)")
    go = replace(go, "type kernelJob struct {", "type kernelJob struct {\n follow bool")
    go = replace(go, "e.jobs <- kernelJob{lo: n * w", "e.jobs <- kernelJob{follow:work < 2*8192*3072, lo: n * w")
    go = replace(
        go, "if groupQwenProjections && b.QNorm == nil &&",
        """if groupLlamaGateUp && executor.chain && chainableQKV(&b,input) {
        w.projectLlamaQKV(executor,&m.Blocks[l])
    } else if groupQwenProjections && b.QNorm == nil &&""",
    )
    f = fixture.read_text()
    f = replace(f, "type trialRequest struct {", "type trialRequest struct {\n Arm string")
    f = replace(f, "type trialSample struct {", "type trialSample struct {\n Arm string\n CPU [7][2]int64")
    f = replace(
        f, "defer e.close()\n\tr := trialResident{m: m, e: e}",
        "r := trialResident{m: m, e: e}\n defer func(){r.e.close()}()",
    )
    f = replace(f, "reply(r.decode(t))", """r.e.close()
        r.e = newResidencyExecutor(4,req.Arm)
        reply(r.decode(t))""")
    f = replace(f, "var sample trialSample", "var sample trialSample\n sample.Arm = r.e.arm")
    f = replace(f, "start := time.Now()", "cpuStart:=residentCPU()\n start := time.Now()")
    f = replace(
        f, "runtime.ReadMemStats(&after)",
        """cpuEnd:=residentCPU()
        for j:=range cpuEnd { sample.CPU[step][j]=cpuEnd[j]-cpuStart[j] }
        runtime.ReadMemStats(&after)""",
    )
    source = fragment("residency")
    if mode == "G":
        diagnostic = root / "handoff.go"
        diagnostic.write_text(fragment("diagnostic"))
        files.append(diagnostic)
        go = replace(go, "type kernelExecutor struct {", "type kernelExecutor struct {\n stats *residencyStep\n stamps [4]deliveryStamp")
        go = replace(go, "type kernelJob struct {", "type kernelJob struct {\n stamp *deliveryStamp")
        go = replace(go, "job.fn(job.lo, job.hi)", "if job.stamp!=nil { job.stamp.begin=time.Now() }\n job.fn(job.lo, job.hi)")
        start = go.index("func (e *kernelExecutor) parallel(")
        end = go.index("// Called once by the owner after its final joined kernel.",start)
        part = go[start:end]
        loop = "for w := 0; w < workers; w++ {"
        part = part[:part.index(loop)] + """var start time.Time
        if e.stats != nil { start = time.Now() }
        """ + part[part.index(loop):]
        part = replace(
            part, "e.jobs <- kernelJob{follow:",
            """var stamp *deliveryStamp
            if e.stats!=nil {
                stamp=&e.stamps[w]
                *stamp=deliveryStamp{before:time.Now()}
            }
            e.jobs <- kernelJob{stamp:stamp,follow:""",
        )
        part = part[:part.rindex("}")] + """
        if e.stats!=nil { e.stats.record(e,n,work,time.Since(start).Nanoseconds()) }
        }
        """
        go = go[:start] + part + go[end:]
        source = replace(source, "// POLL_HIT", "if ok && job.stamp!=nil {job.stamp.hit=true}")
        source = replace(
            source, "// WINDOW_ENTRY",
            "if job.stamp!=nil {job.stamp.begin=time.Now(); job.stamp.attempt=job.follow}",
        )
        f = replace(f, "type trialSample struct {", "type trialSample struct {\n Trace [7]residencyStep")
        f = replace(f, "cpuStart:=", "r.e.stats=&sample.Trace[step]\n cpuStart:=")
        f = replace(f, "runtime.ReadMemStats(&after)", "r.e.stats=nil\n runtime.ReadMemStats(&after)")
    else:
        for mark in ("// POLL_HIT", "// WINDOW_ENTRY"):
            source = replace(source, mark, "")
    main.write_text(go)
    fixture.write_text(f)
    extra.write_text(source)
    cpu.write_text(fragment("cpu"))
    subprocess.run(["gofmt", "-w", *files], check=True)
    tested = checks(src)
    return dict(mode=mode, files={path.name: probe.sha(path) for path in files}, race=tested)


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    for mode in "GT":
        print("building", mode, flush=True)
        build(REV, folder, mode, instrument=lambda src: instrument(src, mode))
