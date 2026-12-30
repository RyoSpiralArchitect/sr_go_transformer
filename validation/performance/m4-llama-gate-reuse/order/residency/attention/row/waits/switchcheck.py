# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Check the real switch, including the clock path, on deterministic synthetic weights."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import shared, stage, verify
from order.panel import require

CHECK = """
expected := 113
if rows == 2 {
    expected = 225
    if arm == "N" { expected = 141 }
}
for i, wave := range sample.Waves {
    if len(wave) != expected || len(sample.Gaps[i]) != expected || r.e.journal != nil {
        t.Fatal("wrong dispatch count",rows,arm,i,len(wave))
    }
}
"""


def add(src, stamped):
    info = shared.instrument(src, stamped)
    path = (src / stage.specialize.MAIN).parent / "fixed_switch_test.go"
    check = (HERE / "switch.go.txt").read_text()
    fixture = verify.bounds.fixture() + stage.rep(check, "// CHECK_WAVES", CHECK if stamped else "")
    require(not path.exists(), "existing switch fixture")
    path.write_text(stage.export.formatted(fixture))
    return info


def check():
    arms = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for key in ("shared", "clocks"):
            stage.build(stage.pair.b.trial.REV, root, key, instrument=lambda src: add(src, key == "clocks"))
            run = subprocess.run(
                [str(root / key), "-test.run=^TestResidentSwitch$", "-test.v"],
                text=True,
                capture_output=True,
                timeout=360,
            )
            require(run.returncode == 0, (run.stdout + run.stderr)[-1500:])
            lines = [line.split()[1:] for line in run.stdout.splitlines() if line.startswith("switch ")]
            require([v[0] for v in lines] == ["2", "1"], "missing switch output")
            arms[key] = lines
    require(arms["shared"] == arms["clocks"], "clock drift")
    return dict(
        order="ZNNZ",
        steps_per_replay=7,
        fields=["rows", "workspace_bytes", "kv_sha256", "last_logits_sha256"],
        cells=arms["shared"],
    )


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
