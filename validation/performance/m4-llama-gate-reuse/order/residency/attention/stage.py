# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""One blocking executor comparing four layer dispatch patterns."""

from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from order.residency import build as parent
from order.panel import require, probe

replace = parent.replace


def stage(src):
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    f = root / "fixed_resident_test.go"
    extra = root / "residency.go"
    lane = root / "lane.go"
    original = main.read_text()
    # Reuse the checked CPU envelope and QKV code. Restore the original job
    # layout, send loop and blocking workers in all arms of this second trial.
    parent.instrument(src, "T")
    go = main.read_text()
    start = "type kernelJob struct {"
    end = "// Called once by the owner after its final joined kernel."
    original_job = original[original.index(start) : original.index(end)]
    original_job = replace(
        original_job,
        "func newKernelExecutor(workers int) *kernelExecutor {",
        """func newKernelExecutor(workers int) *kernelExecutor { return newResidencyExecutor(workers,"M") }
        func newResidencyExecutor(workers int, arm string) *kernelExecutor {
        switch arm { case "M","A","C","F": default: panic("unknown join pattern") }""",
    )
    original_job = replace(
        original_job,
        "&kernelExecutor{workers: workers}",
        '&kernelExecutor{workers:workers,arm:arm,chain:arm=="C" || arm=="F"}',
    )
    anchor = "e.jobs <- kernelJob{lo: n * w"
    i = original_job.rindex("for w := 0; w < workers; w++ {", 0, original_job.index(anchor))
    original_job = original_job[:i] + "e.dispatches++\n" + original_job[i:]
    go = go[: go.index(start)] + original_job + go[go.index(end) :]
    go = replace(go, "type kernelExecutor struct {", "type kernelExecutor struct {\n dispatches int")
    go = replace(
        go,
        "type decodeWorkspace struct {",
        """type decodeWorkspace struct {
        prefixFn func(int,int)
        tailPage []uint16
        badRow [4]int""",
    )
    go = replace(
        go,
        "(groupQwenProjections || groupLlamaGateUp)",
        '(groupQwenProjections || (groupLlamaGateUp && executor.arm!="M"))',
    )
    go = replace(
        go,
        "if groupLlamaGateUp && executor.chain &&",
        """if groupLlamaGateUp && executor.arm=="F" && attention.sharedKV && attention.lanes==4 &&
            b.QB==nil && b.KB==nil && b.VB==nil && chainableQKV(&b,input) {
            if err:=w.projectAndAttend(executor,&m.Blocks[l],l,attention); err!=nil {
                region.End()
                return nil,err
            }
        } else {
        if groupLlamaGateUp && executor.chain &&""",
    )
    anchor = "w.attend(executor, c, l, n, attention)"
    go = replace(go, anchor, anchor + "\n}")
    fixture = replace(
        f.read_text(),
        "type trialSample struct {",
        "type trialSample struct {\n Calls [7]int\n StagedBytes int",
    )
    fixture = replace(fixture, "cpuStart := residentCPU()", "r.e.dispatches=0\n cpuStart := residentCPU()")
    fixture = replace(
        fixture, "cpuEnd := residentCPU()", "cpuEnd := residentCPU()\n sample.Calls[step]=r.e.dispatches"
    )
    fixture = replace(
        fixture,
        "sample.Workspace = r.work.floatBytes()",
        "sample.Workspace = r.work.floatBytes()\n sample.StagedBytes=2*cap(r.work.tailPage)",
    )
    qkv = extra.read_text()
    qkv = qkv[: qkv.index('import "time"')] + qkv[qkv.index("// Only the three projections") :]
    require("runWindow" not in qkv and "follow:" not in go, "polling survived")
    main.write_text(go)
    f.write_text(fixture)
    extra.write_text(qkv)
    lane.write_bytes((HERE / "lane.go.txt").read_bytes())
    files = [f, main, extra, lane, root / "residency_cpu_test.go"]
    test = root / "prefix_lane_test.go"
    test.write_bytes((HERE / "checks.go.txt").read_bytes())
    try:
        subprocess.run(["gofmt", "-w", *files, test], check=True)
        subprocess.run(
            [
                "go",
                "test",
                "-race",
                "-count=1",
                "-timeout=180s",
                "-run",
                "^Test(PrefixLane|KernelExecutor.*|SharedKVAttentionExactAcrossPagesAndLanes|F16RangeRejectionIsAtomic|F16PrefillOverflowKeepsPositionsAndCanRecover|(Qwen|Llama).*GroupedProjection)$",
                "./cmd/monolith",
            ],
            cwd=src,
            env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
            check=True,
        )
        return dict(files={p.name: probe.sha(p) for p in files}, race=probe.sha(test))
    finally:
        test.unlink()


if __name__ == "__main__":
    parent.build(parent.REV, Path(sys.argv[1]).resolve(), "T", instrument=stage)
