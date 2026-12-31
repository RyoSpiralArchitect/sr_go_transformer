# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage either M4 probe into a private, fresh source export."""

import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys

from mixed import HERE, require
import stage


def build_sources(dest, variant):
    require(variant in ("screen", "parity", "server"), "choose screen, parity or server")
    dest = dest.resolve()
    dest.mkdir()
    src = dest / "src"
    src.mkdir()
    files = ("go.mod", "go.sum", "cmd/monolith", "validation/quality/corpus.json")
    archive = subprocess.check_output(["git", "archive", stage.PAIR, *files], cwd=HERE.parents[2])
    subprocess.run(["tar", "-xf", "-"], cwd=src, input=archive, check=True)
    name = "screen.patch.gz" if variant == "screen" else "candidate.patch.gz"
    patch = gzip.decompress((HERE / name).read_bytes())
    subprocess.run(["git", "apply", "--no-index", "-"], cwd=src, input=patch, check=True)
    if variant == "server":
        return
    package = src / "cmd/monolith"
    shutil.copyfile(HERE.parent / "m4-llama-gate-ttft/replay_test.go.txt",
                    package / "gate_parity_test.go")
    if variant == "screen":
        shutil.copyfile(HERE / "mixed_test.go.txt", package / "mixed_test.go")
        return
    runtime = package / "monolith.go"
    probe = (stage.HERE / "study.go.txt").read_text()
    code, probe, switch = stage.instrument(runtime.read_text(), probe, "P")
    runtime.write_text(code)
    (package / "concurrent_study_test.go").write_text(probe)
    (package / "study_switch_test.go").write_text(stage.replace(switch, '"P"', '"PM"'))
    plan = [dict(p, Arm="PM") for p in stage.scenarios("P")]
    (dest / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    subprocess.run(["gofmt", "-w", "monolith.go", "concurrent_study_test.go"],
                   cwd=package, check=True)


if __name__ == "__main__":
    build_sources(Path(sys.argv[1]), sys.argv[2])
