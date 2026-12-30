# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Differential shapes, cancellation and Go allocation classes, outside timings."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import export, stage
from order.residency.attention.row import bounds
from order.panel import load, probe, require

MAIN = stage.specialize.MAIN
BASE = stage.export.BASE
CASES = (
    (1023, 1024, 4),
    (1024, 1024, 4),
    (1024, 1031, 4),
    (2047, 2047, 4),
    (2047, 2048, 4),
    (1024, 1024, 2),
    (1024, 0, 4),
    (1024, 1024, 4),
)


def counters(arm):
    wait = arm in "WCE"
    group = arm in "PCDEQSN"
    hook = "policyGroups++\n"
    cleanup = ""
    if wait:
        hook += "if e.dualWait {policyWaits++}\n"
        cleanup += 'if e.dualWait { t.Fatal("wait policy escaped") }\n'
    if group and arm != "N":
        hook += "if e.dualProjection != nil {policyProjections++}\n"
        cleanup += 'if e.dualProjection != nil {t.Fatal("retained projection")}\n'
    tests = """var policyWaits,policyProjections,policyGroups int
func resetPolicyCounts() {policyWaits,policyProjections,policyGroups = 0,0,0}
func checkPolicy(t *testing.T, e *kernelExecutor, test [3]int, stop int) {
    t.Helper()
    eligible := min(test[0],test[1])>=1024 && max(test[0],test[1])<2048 && test[2]==4
    layers,head:=28,1
    if stop==4 {layers,head=1,0}
    groups:=8
    if test[1]==0 {groups=4}
    wantWaits,wantProjections:=0,0
    if eligible && GROUP {
        groups=DUAL_GROUPS
        wantProjections=PROJECTIONS*layers
    }
    if eligible && WAIT {wantWaits=groups*layers+head}
    if policyGroups!=groups*layers+head || policyWaits!=wantWaits || policyProjections!=wantProjections {
        t.Fatal("route counts", test, stop, policyGroups,policyWaits,policyProjections)
    }
    CLEAN
}
"""
    count = 4 if arm in "DE" else 6 if arm == "Q" else 5
    return hook, tests.replace("CLEAN", cleanup).replace("PROJECTIONS", "1" if arm == "Q" else "2").replace(
        "DUAL_GROUPS", str(count)
    ).replace("GROUP", str(group).lower()).replace("WAIT", str(wait).lower())


def sources(root, arm):
    require(not root.exists(), "existing checkout")
    root.mkdir()
    with subprocess.Popen(["git", "archive", BASE], cwd=stage.export.ROOT, stdout=subprocess.PIPE) as archive:
        subprocess.run(["tar", "-xf", "-"], cwd=root, stdin=archive.stdout, check=True)
        require(archive.wait() == 0, "git archive")
    diff = export.patch(arm)
    subprocess.run(["git", "apply", "--whitespace=error", "-"], input=diff, text=True, cwd=root, check=True)
    for path, text in export.standalone(arm).items():
        require((root / path).read_text() == text, "patch export drift")


def layout(src, env):
    test = (HERE.parent / "workspace_class.go.txt").read_text()
    executor = test.replace("decodeWorkspace", "kernelExecutor").replace(
        "TestWorkspaceClass", "TestExecutorClass"
    )
    result = {}
    path = src / "cmd/monolith/size_probe_test.go"
    require(not path.exists(), "existing size fixture")
    for kind, body in (("workspace", test), ("executor", executor)):
        path.write_text(body)
        try:
            stdout = subprocess.check_output(
                ["go", "test", "-count=1", "-run", "^Test(Workspace|Executor)Class$", "-v", "./cmd/monolith"],
                cwd=src,
                env=dict(env, GOMAXPROCS="1"),
                text=True,
            )
        finally:
            path.unlink()
        (line,) = [v for v in stdout.splitlines() if v.startswith("LAYOUT ")]
        record = json.loads(line.removeprefix("LAYOUT "))
        require(len(record["Rounds"]) == 10, "layout coverage")
        heap = set()
        for i, r in enumerate(record["Rounds"]):
            n = 128 if i % 2 else 0
            require(
                r["Objects"] == r["Mallocs"] == n and (r["Bytes"] % 128 == 0 if n else r["Bytes"] == 0),
                "heap control",
            )
            if n:
                heap.add(r["Bytes"] // n)
        require(len(heap) == 1, "unstable class")
        result[kind] = dict(size=record["ObjectSize"], heap=heap.pop(), rounds=record["Rounds"])
    return result


def differential(src, arm, env):
    main = src / MAIN
    hook, checks = counters(arm)
    anchor = "func (e *kernelExecutor) parallel(n, work int, fn func(lo, hi int)) {"
    original = main.read_text()
    modified = stage.rep(original, anchor, anchor + "\n" + hook)
    if arm == "N":
        entry = "func (w *decodeWorkspace) projectDual(e *kernelExecutor, b *Block, qkv bool) {"
        modified = stage.rep(modified, entry, entry + "\npolicyProjections++")
    test = bounds.fixture() + (HERE / "shapes.go.txt").read_text() + checks
    path = main.parent / "handoff_policy_test.go"
    require(not path.exists(), "existing shape fixture")
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "routes"
        path.write_text(stage.export.formatted(test))
        try:
            main.write_text(modified)
            subprocess.run(
                ["go", "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                cwd=src,
                env=env,
                check=True,
            )
        finally:
            main.write_text(original)
            path.unlink()
        bounds.check.guard()
        result = subprocess.run(
            [binary, "-test.run=^Test(HandoffShape|DualShapes)$", "-test.timeout=5m"],
            cwd=src,
            env=dict(env, GOMEMLIMIT="1GiB"),
            text=True,
            capture_output=True,
        )
        if result.returncode:
            raise ValueError(result.stdout + result.stderr)
        lines = result.stdout.splitlines()
        require(lines[-1] == "PASS", "incomplete cases")
        single, dual = lines[:6], lines[6:-1]
        bounds.verify("Z", single)
        require(
            len(dual) == len(CASES) and [tuple(map(int, r.split()[1:4])) for r in dual] == list(CASES),
            "dual boundaries",
        )
        # A longer intervening context can grow the score capacity. Require
        # identical logits and KV on reuse, and compare every capacity to Z.
        require(dual[1].split()[5:] == dual[-1].split()[5:], "output drift on reuse")
        return dict(probe=probe.sha(binary), single=single, dual=dual)


def check(src, arm):
    env = probe.isolated_go_environment()
    for path, text in export.standalone(arm).items():
        require((src / path).read_text() == text, "wrong runtime")
    bounds.check.guard()
    subprocess.run(
        [
            "go",
            "test",
            "-race",
            "-count=1",
            "-timeout=15m",
            "-run",
            "^Test(Dual|Pending|LlamaGateUp|Qwen.*Grouped|PrefillCancellation"
            + ("|ProjectionDescriptorFootprint" if arm == "N" else "")
            + ")",
            "./cmd/monolith",
        ],
        cwd=src,
        env=dict(env, CGO_ENABLED="1"),
        check=True,
        stdout=sys.stderr,
    )
    return dict(runtime=probe.sha(src / MAIN), layout=layout(src, env), **differential(src, arm, env))


def compare(results):
    z = results["Z"]
    if "N" in results:
        require(results["N"]["layout"] == z["layout"], "compact layout drift")
    require(z["single"] == load(HERE.parent / "static", "bounds.json")["Z"]["cases"], "reference changed")
    for record in results.values():
        require(record["single"] == z["single"] and record["dual"] == z["dual"], "changed outputs")
        require(record["layout"]["workspace"] == z["layout"]["workspace"], "workspace drift")


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    results = {}
    for arm in sys.argv[2:]:
        src = root / ("qa-" + arm)
        if not src.exists():
            sources(src, arm)
        print("checking", arm, file=sys.stderr)
        results[arm] = check(src, arm)
    compare(results)
    print(json.dumps(results, indent=2))
