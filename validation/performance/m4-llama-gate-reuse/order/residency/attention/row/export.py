# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Emit a single direct, testable Go patch against the pinned main revision."""

import difflib
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import build, check
from order.prepare import TEST_REF
from resident import BASE, require

ROOT = HERE.parents[6]


def original(rev, path):
    return subprocess.check_output(["git", "show", rev + ":" + path], cwd=ROOT, text=True)


def formatted(text):
    return subprocess.check_output(["gofmt"], input=text, text=True)


def standalone(arm):
    require(arm in tuple(build.ARMS), "choose F, R, B or D")
    main = "cmd/monolith/monolith.go"
    grouped = "cmd/monolith/qwen_qkv_test.go"
    test = "cmd/monolith/pending_row_test.go"
    code = formatted(build.candidate(original(build.trial.REV, main), arm))
    require(
        all(
            v not in code
            for v in ("projectSelected(", "newResidencyExecutor(", "dispatches++", "residentCPU(")
        ),
        "test instrumentation",
    )
    require(("tailPage" in code) == (arm in "FR"), "scratch field")
    return {main: code, grouped: original(TEST_REF, grouped), test: formatted(check.checks(arm))}


def patch(arm):
    chunks = []
    for path, new in standalone(arm).items():
        added = path.endswith("/pending_row_test.go")
        old = "" if added else original(BASE, path)
        chunks.extend(
            difflib.unified_diff(
                old.splitlines(True),
                new.splitlines(True),
                fromfile="/dev/null" if added else "a/" + path,
                tofile="b/" + path,
            )
        )
    return "".join(chunks)


if __name__ == "__main__":
    sys.stdout.write(patch(sys.argv[1]))
