# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check all tail paths against independent projection, store and attention."""

from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import build as b
from resident import phase, probe, require

replace = b.replace


def checks(arm=None):
    text = (HERE / "checks.go.txt").read_text()
    qkv = b.trial.fragment("residency")
    method = qkv[
        qkv.index("func (w *decodeWorkspace) projectLlamaQKV(") : qkv.index(
            "func (w *decodeWorkspace) projectLlamaRange("
        )
    ]
    method = method[: method.index("if w.llamaFn")] + method[method.index("w.projectionBlock = b") :]
    if arm:
        require(arm in tuple(b.ARMS), "bad test arm")
        text = replace(text, '[]string{"F", "R", "B", "D"}', '[]string{"' + arm + '"}')
        text = replace(text, "newResidencyExecutor(4, arm)", "newKernelExecutor(4)")
        require(text.count("f.projectSelected(") == 2, "wrong call count")
        text = text.replace(
            "f.projectSelected(", "f.projectAndAttend(" if arm == "F" else "f.projectAndAttendRow("
        )
        if arm in "BD":
            begin = text.index("if 2*cap(f.tailPage)")
            text = text[:begin] + text[text.index("for i, p := range left.Pages", begin) :]
    if arm != "F":
        codes = (HERE / "codes.go.txt").read_text()
        text += "\n" + codes[codes.index("func TestPendingHalfCodes") :]
    return text + "\n" + replace(method, "w.llamaFn", "w.projectLlamaRange")


def run():
    with phase.fixed.staged_sources(b.trial.REV) as (src, _):
        root = src / "cmd/monolith"
        main, test = root / "monolith.go", root / "pending_test.go"
        main.write_text(b.matched(main.read_text()))
        test.write_text(checks())
        subprocess.run(["gofmt", "-w", main, test], check=True)
        print("runtime", probe.sha(main), "tests", probe.sha(test), flush=True)
        subprocess.run(
            [
                "go",
                "test",
                "-race",
                "-count=1",
                "-v",
                "-timeout=8m",
                "-run",
                "^Test(PendingRows|PendingHalfCodes|KernelExecutor.*|SharedKVAttentionExactAcrossPagesAndLanes|F16RangeRejectionIsAtomic|F16PrefillOverflowKeepsPositionsAndCanRecover|(Qwen|Llama).*GroupedProjection)$",
                "./cmd/monolith",
            ],
            cwd=src,
            env=dict(probe.isolated_go_environment(), CGO_ENABLED="1", GOMAXPROCS="4"),
            check=True,
        )


if __name__ == "__main__":
    run()
