# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Emit one ordinary candidate with regression tests against the pinned main."""

from pathlib import Path
import difflib
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import stage
from order.residency.attention.row import export, specialize
from order.panel import require


def standalone(arm):
    if arm == "A":
        from order.residency.attention.row.values import make

        return make.verified_export()
    require(arm in tuple(stage.ARMS + stage.NEXT + stage.LADDER + "N"), "unknown direct policy")
    files = specialize.standalone("Z")
    code = stage.runtime(files[specialize.MAIN], arm)
    require(
        all(
            x not in code
            for x in (
                "dispatchStamp",
                "groupOption",
                "waitOption",
                "gateOption",
                "activateOption",
                "handoffOption",
                "tailPage",
                "dispatchJournal",
                "residentCPU(",
            )
        ),
        "instrumentation",
    )
    files[specialize.MAIN] = code
    for part, arms in (("wait", "WCE"), ("project", "PCDEQSN"), ("handoff", "DE")):
        if arm in arms:
            text = (HERE / f"{part}_test.go.txt").read_text()
            if arm == "N":
                text = stage.rep(text, "e.dualProjection != nil || ", "")
                point = "for pass := 0; pass < 2; pass++ {"
                text = stage.rep(text, point, (HERE / "compact_test.go.txt").read_text() + point)
                point = "b.Up.q4Native = false"
                text = stage.rep(
                    text,
                    point,
                    """single()
                if got := testing.AllocsPerRun(3,func(){
                    w.projectDual(e, &b, true)
                    w.projectDual(e, &b, false)
                }); got != 0 {t.Fatal("warm callbacks allocated",got)}
                check()
                """
                    + point,
                )
            if arm in ("S", "N") and part == "project":
                point = "linearQ4FourInto(e, expected, w.N, pair.weight, 2)"
                text = stage.rep(
                    text,
                    point,
                    point
                    + """
                if pair.weight==b.Gate {
                    for i,v:=range expected {
                        expected[i]=float32(float64(v)/(1+math.Exp(-float64(v)))) * w.U[i]
                    }
                }""",
                )
            files[f"cmd/monolith/dual_{part}_test.go"] = export.formatted(text)
    return files


def patch(arm):
    chunks = []
    for path, new in standalone(arm).items():
        added = path.endswith("/pending_row_test.go") or "/dual_" in path or "/attention_three_" in path
        old = "" if added else export.original(export.BASE, path)
        chunks.extend(
            difflib.unified_diff(
                old.splitlines(True),
                new.splitlines(True),
                fromfile="/dev/null" if added else "a/" + path,
                tofile="b/" + path,
            )
        )
    if arm in ("N", "A"):
        # Older instrumentation assumes three consecutive compact
        # projections and a distinct attention call on every path.
        # Restore the context marker before tab-indented Go lines. The
        # template stores just the tabs to avoid space-before-tab indents.
        template = (HERE / "probe.patch.txt").read_text()
        chunks.append(template.replace("\n\t", "\n \t"))
    return "".join(chunks)


if __name__ == "__main__":
    sys.stdout.write(patch(sys.argv[1]))
