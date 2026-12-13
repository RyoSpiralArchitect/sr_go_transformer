# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Race-check the disposable M4 variants against separate projections."""
import subprocess
from experiment import PARENT, load, overlay, phase, probe, replace

revision = load(PARENT, "B.json")["revision"]
env = dict(probe.isolated_go_environment(), CGO_ENABLED="1")
test = subprocess.check_output(
    ["git", "show", "0a99a48a55b7fd8cd31c464c6a275c6f7d7ecc4f:cmd/monolith/qwen_qkv_test.go"],
    cwd=PARENT, text=True)
for arm in ("C", "X", "Y"):
    with phase.fixed.staged_sources(revision) as (src, _):
        overlay(src, arm)
        body = test
        if arm != "C":
            anchor = "work.projectGroupedGateUp(e, &blocks[pass])"
            body = replace(test, anchor, """var stats workerStats
            e.stats = &stats
            """+anchor+"""
            e.stats = nil
            if stats.Calls != 1 || stats.LastCPU <= 0 ||
                stats.Tiles[0]+stats.Tiles[1]+stats.Tiles[2]+stats.Tiles[3] != 256 {
                t.Fatal("missing worker sample", stats)
            }""")
        (src/"cmd/monolith/qwen_qkv_test.go").write_text(body)
        print("Checking", arm, flush=True)
        subprocess.run(["go", "test", "-race", "-count=1", "-run", "Test(Qwen|Llama).*GroupedProjection",
                        "./cmd/monolith"], cwd=src, env=env, check=True)
