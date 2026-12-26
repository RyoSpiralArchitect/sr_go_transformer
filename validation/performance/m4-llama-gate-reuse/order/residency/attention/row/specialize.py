# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Apply a small Go specialization only to the exact direct B source."""

import difflib
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import export
from order.panel import load, probe, require

MAIN = "cmd/monolith/monolith.go"
DELTA = HERE / "pending-head.patch"


def apply(src):
    path = src / MAIN
    require(probe.sha(path) == load(HERE, "B.json")["diagnostic"]["runtime"], "B source drift")
    subprocess.run(["git", "apply", "--unidiff-zero", DELTA], cwd=src, check=True)
    require(export.formatted(path.read_text()) == path.read_text(), "unformatted specialization")
    return probe.sha(path)


def standalone(arm):
    require(arm == "Z", "expected Z")
    files = export.standalone("B")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / MAIN
        path.parent.mkdir(parents=True)
        path.write_text(files[MAIN])
        apply(Path(tmp))
        files[MAIN] = path.read_text()
    return files


def patch(arm):
    code = standalone(arm)[MAIN]
    old = export.original(export.BASE, MAIN)
    main = difflib.unified_diff(
        old.splitlines(True), code.splitlines(True), fromfile="a/" + MAIN, tofile="b/" + MAIN
    )
    # Retain exactly B's grouped projection and pending-row tests.
    previous = export.patch("B")
    return "".join(main) + previous[previous.index("--- a/cmd/monolith/qwen_qkv_test.go\n") :]


if __name__ == "__main__":
    sys.stdout.write(patch("Z"))
