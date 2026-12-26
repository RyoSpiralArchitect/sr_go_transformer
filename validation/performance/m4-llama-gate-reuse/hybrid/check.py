# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Exercise the hybrid on a real-size synthetic layer with race detection."""
import subprocess
from hybrid_panel import HERE, PARENT, load, overlay, probe, require
from resident import phase

revision = load(PARENT, "B.json")["revision"]
test = subprocess.check_output(
    ["git", "show", "d7fc3aac9c3bd201ee84602f06c3187776d3101a:cmd/monolith/qwen_qkv_test.go"],
    cwd=PARENT, text=True)
with phase.fixed.staged_sources(revision) as (src, _):
    manifest = overlay(src)
    require(manifest == load(HERE, "H.json")["diagnostic"], "wrong hybrid overlay")
    (src/"cmd/monolith/qwen_qkv_test.go").write_text(test)
    subprocess.run(["go", "test", "-race", "-count=3", "-run", "Test(Qwen|Llama).*GroupedProjection",
                    "./cmd/monolith"], cwd=src, env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"),
                   check=True)
