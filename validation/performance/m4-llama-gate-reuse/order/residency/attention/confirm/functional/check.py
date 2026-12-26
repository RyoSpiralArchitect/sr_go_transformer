# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check generation and length boundaries with bounded, shared synthetic weights."""

import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from order.residency.attention.confirm import direct, run
from order.residency import collect
from order.panel import host
from resident import phase, probe, require

HERE = Path(__file__).resolve().parent
CASES = ((1023, 4, 1), (1024, 4, 1), (2047, 4, 1), (2048, 4, 1), (1024, 2, 1), (1024, 4, 2))


def parse(text, arm):
    cases = []
    response = None
    for line in text.splitlines():
        if line.startswith("shape "):
            _, length, workers, rows, extra, logits, kv = line.split()
            config = (int(length), int(workers), int(rows))
            active = arm == "F" and config in (CASES[1], CASES[2])
            require(int(extra) == (131072 if active else 0), "unexpected scratch allocation")
            require(all(re.fullmatch("[0-9a-f]{64}", s) for s in (logits, kv)), "invalid digest")
            cases.append(dict(config=list(config), scratch=int(extra), logits=logits, kv=kv))
        elif line.startswith("response "):
            _, prompt, count, distinct, digest = line.split()
            require(response is None and (prompt, count) == ("1024", "64"), "generation lengths")
            require(2 <= int(distinct) <= 64 and re.fullmatch("[0-9a-f]{64}", digest), "completion")
            response = dict(prompt=int(prompt), count=int(count), distinct=int(distinct), digest=digest)
    require(tuple(tuple(r["config"]) for r in cases) == CASES, "boundary coverage")
    require(response and text.splitlines()[-1] == "PASS", "incomplete test")
    return dict(boundaries=cases, response=response)


def verify(records):
    builds = run.manifests()
    for arm, rec in records.items():
        require(rec["runtime"] == builds[arm]["diagnostic"]["runtime"], "runtime changed")
        require(
            rec["revision"] == builds[arm]["revision"] and rec["go"] == builds[arm]["go"], "build changed"
        )
        require(parse(rec["receipt"], arm) == rec["result"], "unmatched test receipt")
    m, f = (records[a]["result"] for a in "MF")
    for a, b in zip(m["boundaries"], f["boundaries"]):
        require((a["logits"], a["kv"]) == (b["logits"], b["kv"]), "forward divergence")
    require(m["response"] == f["response"], "completion divergence")
    return dict(
        builds=records,
        inputs={
            name: probe.sha(HERE / name)
            for name in ("shape.go.txt", "check.py", "protocol.md", "../direct.py")
        },
    )


def guard():
    now = host()
    # This fixture checks bits only. The timing experiments still require AC.
    require(now["low_power"] == 0, "low power mode")
    if now["power"] != collect.settle.AC:
        charge = re.search(r"(\d+)%", probe.command("/usr/bin/pmset", "-g", "batt"))
        require(
            now["power"] == "Now drawing from 'Battery Power'" and charge and int(charge[1]) >= 50,
            "low or unknown charge",
        )
    require(now["memory"]["free_percent"] >= 30, "memory pressure")


def execute(folder):
    env = dict(probe.isolated_go_environment(), GOMEMLIMIT="1GiB", GOMAXPROCS="4")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    records = {}
    for arm, ref in run.manifests().items():
        guard()
        require(probe.command("go", "version", env=env) == ref["go"], "compiler changed")
        exe = folder / arm
        with phase.fixed.staged_sources(ref["revision"]) as (src, record):
            require(record["sources"] == ref["sources"], "package changed")
            package = src / "cmd/monolith"
            main = package / "monolith.go"
            if arm == "F":
                main.write_text(direct.direct(main.read_text()))
                subprocess.run(["gofmt", "-w", main], check=True)
            require(probe.sha(main) == ref["diagnostic"]["runtime"], "runtime mismatch")
            (package / "handoff_shape_test.go").write_bytes((HERE / "shape.go.txt").read_bytes())
            subprocess.run(
                ["go", "test", "-c", "-trimpath", "-buildvcs=false", "-o", exe, "./cmd/monolith"],
                cwd=src,
                env=env,
                check=True,
            )
        print("checking", arm, file=sys.stderr, flush=True)
        path = folder / (arm + ".log")
        with path.open("xb") as log:
            proc = subprocess.Popen(
                [exe, "-test.run=^TestHandoffShape$", "-test.timeout=20m"],
                cwd=HERE.parents[7],  # TestMain walks up to go.mod before running tests.
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                while True:
                    try:
                        require(proc.wait(timeout=5) == 0, "shape test failed")
                        break
                    except subprocess.TimeoutExpired:
                        guard()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        guard()
        text = path.read_text()
        records[arm] = dict(
            revision=ref["revision"],
            go=ref["go"],
            runtime=ref["diagnostic"]["runtime"],
            executable=probe.sha(exe),
            receipt=text,
            result=parse(text, arm),
        )
        print("passed", arm, file=sys.stderr, flush=True)
    return verify(records)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        result = verify(json.loads((HERE / "result.json").read_text())["builds"])
    else:
        result = execute(Path(sys.argv[1]).resolve())
    print(json.dumps(result, indent=2))
