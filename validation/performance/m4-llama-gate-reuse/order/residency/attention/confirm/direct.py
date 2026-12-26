# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build a direct candidate and an unchanged main with the same test-only fixture."""

from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency import build as trial
from resident import BASE, build, probe, require

replace = trial.replace


def direct(source):
    """Reuse the checked kernels without installing the experimental dispatcher."""
    text = replace(
        source,
        "type decodeWorkspace struct {",
        """type decodeWorkspace struct {
        prefixFn func(int,int)
        tailPage []uint16
        badRow [4]int""",
    )
    anchor = "if groupQwenProjections && b.QNorm == nil &&"
    text = replace(
        text,
        anchor,
        """if groupLlamaGateUp && attention.sharedKV && attention.lanes==4 &&
        b.QB==nil && b.KB==nil && b.VB==nil && chainableQKV(&b,input) {
        if err:=w.projectAndAttend(executor,&m.Blocks[l],l,attention); err!=nil {
            region.End()
            return nil,err
        }
    } else {
    """
        + anchor,
    )
    end = "w.attend(executor, c, l, n, attention)"
    text = replace(text, end, end + "\n}")
    qkv = trial.fragment("residency")
    helper = qkv[qkv.index("func chainableQKV(") : qkv.index("func (w *decodeWorkspace) projectLlamaQKV(")]
    helper += qkv[qkv.index("func (w *decodeWorkspace) projectLlamaRange(") :]
    lane = (HERE.parent / "lane.go.txt").read_text()
    helper += "\n" + lane[lane.index("const (") :]
    anchor = "func (w *decodeWorkspace) projectGroupedGateUp("
    # Insert before the doc comment for the grouped projection.
    at = text.rindex("\n}\n", 0, text.index(anchor)) + 3
    return text[:at] + "\n" + helper + "\n" + text[at:]


def race(src):
    # The reference code in the staged check is the C arm. Keep it test-only.
    path = src / "cmd/monolith/prefix_lane_test.go"
    test = replace(
        (HERE.parent / "checks.go.txt").read_text(), 'newResidencyExecutor(4, "F")', "newKernelExecutor(4)"
    )
    qkv = trial.fragment("residency")
    method = qkv[
        qkv.index("func (w *decodeWorkspace) projectLlamaQKV(") : qkv.index(
            "func (w *decodeWorkspace) projectLlamaRange("
        )
    ]
    method = method[: method.index("if w.llamaFn")] + method[method.index("w.projectionBlock = b") :]
    path.write_text(test + "\n" + replace(method, "w.llamaFn", "w.projectLlamaRange"))
    try:
        subprocess.run(["gofmt", "-w", path], check=True)
        subprocess.run(
            [
                "go",
                "test",
                "-race",
                "-count=1",
                "-timeout=180s",
                "-run",
                "^Test(BindPacked|PrefixLane|KernelExecutor.*|SharedKVAttentionExactAcrossPagesAndLanes|F16RangeRejectionIsAtomic|F16PrefillOverflowKeepsPositionsAndCanRecover|(Qwen|Llama).*GroupedProjection)$",
                "./cmd/monolith",
            ],
            cwd=src,
            env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
            check=True,
        )
        return probe.sha(path)
    finally:
        path.unlink()


def stage(src, arm):
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    original = main.read_text()
    require(arm in ("M", "F"), "invalid study arm")
    if arm == "F":
        main.write_text(direct(original))
        subprocess.run(["gofmt", "-w", main], check=True)
    file = root / "fixed_resident_test.go"
    cpu = root / "residency_cpu_test.go"
    mapped = root / "mapped_weights_test.go"
    mapped.write_bytes((HERE / "mapped.go.txt").read_bytes())
    clocks = trial.fragment("cpu").replace("[2]int64", "[4]int64")
    cpu.write_text(replace(clocks, "u.Stime.Nano()", "u.Stime.Nano(),u.Majflt,u.Inblock"))
    f = replace(file.read_text(), "import (", 'import (\n "runtime/debug"')
    f = replace(
        f, 'reply(map[string]any{"ready": true', 'debug.FreeOSMemory()\n reply(map[string]any{"ready": true'
    )
    f = replace(
        f,
        "tok, err := loadHFTokenizer",
        "defer mapResident(t,m)()\n debug.FreeOSMemory()\n tok, err := loadHFTokenizer",
    )
    f = replace(f, "type trialSample struct {", "type trialSample struct {\n CPU,IO [7][2]int64")
    f = replace(f, "start := time.Now()", "cpuStart:=residentCPU()\n start := time.Now()")
    f = replace(
        f,
        "runtime.ReadMemStats(&after)",
        """cpuEnd:=residentCPU()
        for j:=0;j<2;j++ {
            sample.CPU[step][j]=cpuEnd[j]-cpuStart[j]
            sample.IO[step][j]=cpuEnd[j+2]-cpuStart[j+2]
        }
        runtime.ReadMemStats(&after)""",
    )
    file.write_text(f)
    subprocess.run(["gofmt", "-w", file, cpu], check=True)
    go = main.read_text()
    require((go == original) == (arm == "M"), "main input drift")
    require(("w.projectAndAttend(" in go) == (arm == "F"), "wrong attention route")
    require(
        not any(
            k in go
            for k in ("newResidencyExecutor", "executor.arm", "e.dispatches++", "runWindow(", "residentCPU(")
        ),
        "experimental hook",
    )
    return dict(
        runtime=probe.sha(main),
        cpu=probe.sha(cpu),
        mapping=probe.sha(mapped),
        race=race(src) if arm == "F" else None,
    )


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    for arm, revision in (("M", BASE), ("F", trial.REV)):
        print("building", arm, flush=True)
        build(revision, folder, arm, instrument=lambda src: stage(src, arm))
