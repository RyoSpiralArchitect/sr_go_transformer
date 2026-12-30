# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify route selection even when the candidate retains zero page storage."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import build, export
from order.residency.attention.confirm.functional import check
from order.panel import load, probe, require


def fixture():
    body = (check.HERE / "shape.go.txt").read_text()
    body = body[: body.index("prompt := strings.Repeat(")] + "}\n"
    body = (
        body.replace('"encoding/json"', "")
        .replace('"strings"', "")
        .replace("m, tok := shapeModel()", "m, _ := shapeModel()")
    )
    body = build.replace(
        body,
        "scratch := 0",
        """active:=w.prefixFn!=nil
    scratch:=0""",
    )
    return export.formatted(
        build.replace(body, 'fmt.Printf("shape %d', 'fmt.Printf("route %t %d').replace(
            "length, workers, rows, scratch, ldig.Sum(nil)",
            "active, length, workers, rows, scratch, ldig.Sum(nil)",
        )
    )


def verify(arm, lines):
    ref = load(check.HERE, "result.json")["builds"]["M"]["result"]["boundaries"]
    require(len(lines) == len(ref) == len(check.CASES), "boundary drift")
    for case, line, want in zip(check.CASES, lines, ref):
        marker, used, n, threads, rows, size, logits, kv = line.split()
        require(marker == "route" and arm in ("R", "B", "D", "Z"), "incorrect probe")
        require(case == tuple(map(int, (n, threads, rows))) == tuple(want["config"]), "wrong boundary")
        active = case in (check.CASES[1], check.CASES[2])
        require(used == str(active).lower(), "incorrect dispatch")
        require(int(size) == (build.SCRATCH[arm] if active and arm != "Z" else 0), "unexpected scratch")
        require(logits == want["logits"] and kv == want["kv"], "changed logits or KV")


def run(folder, arms="RBD"):
    env = dict(probe.isolated_go_environment(), GOMEMLIMIT="1GiB")
    code = fixture()
    result = {}
    for arm in arms:
        root = folder / arm
        record = load(root, "build.json")
        src = root / "src"
        require(
            record["arm"] == arm and probe.sha(src / "cmd/monolith/monolith.go") == record["runtime"],
            "source mismatch",
        )
        with tempfile.TemporaryDirectory() as tmp:
            check.guard()
            path = src / "cmd/monolith/pending_route_test.go"
            with path.open("x") as f:
                f.write(code)
            try:
                binary = Path(tmp) / "bounds"
                subprocess.run(
                    ["go", "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                    env=env,
                    cwd=src,
                    check=True,
                )
            finally:
                path.unlink()
            check.guard()
            lines = subprocess.check_output(
                [binary, "-test.run=^TestHandoffShape$", "-test.timeout=3m"], cwd=src, env=env, text=True
            ).splitlines()
            require(lines[-1] == "PASS", "incomplete execution")
            verify(arm, lines[:-1])
            result[arm] = dict(build=record, binary=probe.sha(binary), cases=lines[:-1])
    return result


if __name__ == "__main__":
    require(sys.argv[2:] in ([], ["Z"]), "use OUT or OUT Z")
    print(json.dumps(run(Path(sys.argv[1]).resolve(), "Z" if sys.argv[2:] else "RBD"), indent=2))
