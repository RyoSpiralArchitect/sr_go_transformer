# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Count the fixed cost of priming N's existing callback slots independently."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import export, stage, verify
from order.panel import load, probe, require

# Run only after the numeric comparison. No input, weight or worker allocation
# belongs in the observed interval. Between rounds vary only the non-nil slots.
BODY = """for repeat:=0; repeat<3; repeat++ {
    for _,reset:=range []int{0,1,2,3,0} {
        if reset&1!=0 {w.qkvFn=nil}
        if reset&2!=0 {w.gateUpFn=nil}
        var before,after runtime.MemStats
        runtime.ReadMemStats(&before)
        w.projectDual(e,&b,true)
        w.projectDual(e,&b,false)
        runtime.ReadMemStats(&after)
        check()
        t.Logf("CALLBACK %d %d %d %d",repeat,reset,after.Mallocs-before.Mallocs,after.TotalAlloc-before.TotalAlloc)
    }
}
"""


def decode(log):
    actual = [
        list(map(int, line.split("CALLBACK ")[1].split())) for line in log.splitlines() if "CALLBACK " in line
    ]
    require(
        [r[:2] for r in actual] == [[i, k] for i in range(3) for k in (0, 1, 2, 3, 0)],
        "incomplete callback sweep",
    )
    return actual


def run(src):
    files = export.standalone("N")
    info = load(HERE, "verified-compact.json")["N"]
    require(probe.sha(src / verify.MAIN) == info["runtime"], "unverified runtime")
    test = "cmd/monolith/dual_project_test.go"
    path = src / test
    require(path.read_text() == files[test], "changed test")
    text = stage.rep(files[test], "b.Up.q4Native = false", BODY + "\nb.Up.q4Native = false")
    env = dict(probe.isolated_go_environment(), GOMAXPROCS="1")
    with tempfile.TemporaryDirectory() as tmp:
        replacement = Path(tmp) / "cold_test.go"
        replacement.write_text(stage.export.formatted(text))
        overlay = Path(tmp) / "overlay.json"
        overlay.write_text(json.dumps({"Replace": {str(path): str(replacement)}}))
        log = subprocess.check_output(
            [
                "go",
                "test",
                "-count=1",
                "-timeout=5m",
                "-overlay=" + str(overlay),
                "-run",
                "^TestDualProjection$",
                "-v",
                "./cmd/monolith",
            ],
            cwd=src,
            env=env,
            text=True,
        )
        return dict(
            runtime=info["runtime"],
            probe=probe.sha(replacement),
            go=probe.command("go", "version", env=env),
            columns=["repeat", "reset_mask", "allocations", "bytes"],
            rounds=decode(log),
        )


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]).resolve()), indent=2))
