# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check transfer, reuse and exact output with and without a forced late start."""
import subprocess
from adaptive_panel import HERE, PARENT, load, overlay, probe, replace, require
from resident import phase

revision = load(PARENT, "B.json")["revision"]
test = subprocess.check_output(
    ["git", "show", "f0a541a43942adf679bcf7b677e4fc64de88e3a7:cmd/monolith/qwen_qkv_test.go"],
    cwd=PARENT, text=True)
anchor = "work.projectGroupedGateUp(e, &blocks[pass])"
forced = """
        // Finish lane zero while lane one has not begun.
        work.projectionBlock = &blocks[pass]
        clear(work.tailState[:])
        clear(work.G)
        clear(work.U)
        work.projectGroupedGateUpRange(0, 1)
        if work.tailState != [4]uint32{1,2,0,0} { t.Fatal("expected one handoff", work.tailState) }
        for i := 64*32; i < 128*32; i++ {
            if i < 120*32 {
                if work.G[i] != 0 || work.U[i] != 0 { t.Fatal("helper wrote owner rows") }
            } else if work.G[i] != wantA[i] || work.U[i] != wantB[i] { t.Fatal("missing helper rows") }
        }
        work.projectGroupedGateUpRange(1,4)
        for i := range work.G {
            if math.Float32bits(work.G[i]) != math.Float32bits(wantA[i]) ||
               math.Float32bits(work.U[i]) != math.Float32bits(wantB[i]) { t.Fatal("forced output drift", i) }
        }
        work.projectionBlock = nil
        clear(work.G)
        clear(work.U)
"""
for arm in "SW":
    with phase.fixed.staged_sources(revision) as (src, _):
        receipt = overlay(src, arm == "W")
        require(receipt["files"]["monolith.go"] == load(HERE, arm+".json")["diagnostic"]["files"]["monolith.go"],
                "wrong overlay")
        (src/"cmd/monolith/qwen_qkv_test.go").write_text(replace(test, anchor, forced+anchor))
        print("Race test", arm, flush=True)
        subprocess.run(["go", "test", "-race", "-count=3", "-run", "Test(Qwen|Llama).*GroupedProjection",
                        "./cmd/monolith"], cwd=src, env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
                       check=True)
