# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage routing variants in private, content-checked copies of the package."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from prepare import PARENT, REV, TEST, TEST_REF, build, overlay, probe, replace


def fragment(name):
    return (HERE / (name + ".go.txt")).read_text()


def race(src, diagnostic):
    target = src / TEST
    saved = target.read_bytes()
    checks = target.with_name("channel_checks_test.go")
    reference = subprocess.check_output(["git", "show", TEST_REF + ":" + TEST], cwd=PARENT, text=True)
    reference = replace(
        reference,
        "work.projectGroupedGateUp(e, &blocks[pass])",
        "checkChannels(t, &work, &blocks[pass], wantA, wantB)",
    )
    code = fragment("verify")
    if diagnostic:
        code = replace(code, "// DIAGNOSTIC_SETUP", "test.trace = new(channelStep)")
        code = replace(
            code,
            "// DIAGNOSTIC_CHECK",
            """for slot, j := range test.trace.Jobs[0] {
            private := arm == "D" || arm == "P"
            if j[0] != int64(plan[0][slot]) || (j[2]==1) != private || j[3]!=64 ||
                (private && j[1] != int64((slot+1)%4)) || j[4]>j[5] || j[4]>j[6] ||
                j[6]>=j[7] || j[7]>test.trace.Joined[0] { t.Fatal(arm, slot, j) }
        }""",
        )
    try:
        target.write_text(reference)
        checks.write_text(code)
        subprocess.run(["gofmt", "-w", target, checks], check=True)
        subprocess.run(
            [
                "go",
                "test",
                "-race",
                "-count=1",
                "-timeout=150s",
                "-run",
                "^Test((Llama|Qwen).*GroupedProjection|KernelExecutor.*|ChannelCoverage)$",
                "./cmd/monolith",
            ],
            cwd=src,
            env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
            check=True,
        )
        return {p.name: probe.sha(p) for p in (target, checks)}
    finally:
        target.write_bytes(saved)
        checks.unlink(missing_ok=True)


def instrument(src, mode):
    overlay(src, "N")
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    fixture = root / "fixed_resident_test.go"
    queue = root / "order_dispatch.go"
    route = root / "route.go"
    paths = [main, fixture, queue, route]
    impl = fragment("route")
    code = replace(
        main.read_text(), "type kernelExecutor struct {", "type kernelExecutor struct {\n channelRoute"
    )
    a = code.index("func newKernelExecutor(workers int)")
    b = code.index("func (e *kernelExecutor) parallel(", a)
    code = (
        code[:a]
        + """func newKernelExecutor(workers int) *kernelExecutor {
        return newChannelExecutor(workers, "Q", 0)
    }
    """
        + code[b:]
    )
    code = replace(code, "e.jobs <- kernelJob{lo: n * w", "e.ordinary[w] <- kernelJob{lo: n * w")
    a = code.index("// Called once by the owner after its final joined kernel.")
    b = code.index("type Param struct {", a)
    code = code[:a] + code[b:]
    f = replace(
        fixture.read_text(),
        "type trialRequest struct {",
        "type trialRequest struct {\n Arm string\n Rotation int",
    )
    f = replace(f, "type trialSample struct {", "type trialSample struct {\n Arm string\n Rotation int")
    f = replace(
        f,
        "var sample trialSample",
        "var sample trialSample\n sample.Arm, sample.Rotation = r.e.arm, r.e.rotation",
    )
    f = replace(
        f,
        "defer e.close()\n\tr := trialResident{m: m, e: e}",
        "r := trialResident{m: m, e: e}\n defer func(){r.e.close()}()",
    )
    f = replace(
        f,
        "r.orders = req.Orders",
        """r.orders = req.Orders
        r.e.close()
        r.e = newChannelExecutor(4, req.Arm, req.Rotation)""",
    )
    send = queue.read_text()
    if mode == "T":
        send = replace(
            send,
            "for _, region := range order {\n\t\tr := int(region)",
            "for slot, region := range order {\n\t\tr := int(region)",
        )
        send = replace(send, "e.jobs <- kernelJob{", "e.gate[slot] <- kernelJob{")
    elif mode == "G":
        lag = root / "channel_lag.go"
        paths.append(lag)
        lag.write_text(fragment("lag"))
        send = send[: send.index("func (e *kernelExecutor) sendGate(")]
        code = replace(code, "e.sendGate(w.gateUpFn)", "e.sendGate(w)")
        code = replace(code, "type kernelJob struct {", "type kernelJob struct {\n stamp *channelStamp")
        code = replace(
            code,
            "type decodeWorkspace struct {",
            "type decodeWorkspace struct {\n tiles [4]struct{count int; _ [120]byte}",
        )
        code = replace(
            code,
            "linearQ4Range(&up, tiles*lo, tiles*hi)",
            "linearQ4Range(&up, tiles*lo, tiles*hi)\n w.tiles[lo].count = tiles*(hi-lo)",
        )
        impl = replace(
            impl,
            "type channelRoute struct {",
            "type channelRoute struct {\n trace *channelStep\n stamps [4]channelStamp",
        )
        impl = replace(impl, "var ok bool", "var ok, personal bool")
        impl = replace(impl, "case job, ok = <-private:", "case job, ok = <-private:\n personal=true")
        impl = replace(
            impl,
            "for job := range in {\n\t\tjob.fn(job.lo, job.hi)",
            "personal := e.jobs == nil\n for job := range in {\n job.measure(id, personal)",
        )
        impl = replace(impl, "job.fn(job.lo, job.hi)", "job.measure(id, personal)")
        f = replace(f, "type trialSample struct {", "type trialSample struct {\n Trace [7]channelStep")
        f = replace(f, "r.e.gateIndex = 0", "r.e.trace = &sample.Trace[step]\n r.e.gateIndex = 0")
        f = replace(f, "r.e.plan = nil", "r.e.trace = nil\n r.e.plan = nil")
    else:
        raise ValueError(mode)
    for path, content in ((main, code), (fixture, f), (queue, send), (route, impl)):
        path.write_text(content)
    subprocess.run(["gofmt", "-w", *paths], check=True)
    tested = race(src, mode == "G")
    return dict(mode=mode, files={path.name: probe.sha(path) for path in paths}, race=tested)


if __name__ == "__main__":
    for mode in "GT":
        print("building", mode, flush=True)
        build(REV, Path(sys.argv[1]).resolve(), mode, instrument=lambda src: instrument(src, mode))
