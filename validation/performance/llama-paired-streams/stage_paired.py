# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Make a test-only export with one admission fence and a mixed-head counter."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "llama-prompt-suffix"))
import stage_suffix

stage = stage_suffix.stage
RUNTIME = "fcf9b9fb57ca0f11f3bb94c9acb8d80140c8c624"


def scenarios(mode):
    if mode == "bits":
        return stage.scenarios("P")
    if mode != "actor":
        raise ValueError("use bits or actor")
    plan = []
    for group, i in [("warm", 0)] + [
            (g, k) for k in range(12)
            for g in (("pair", "different") if k % 2 == 0 else ("different", "pair"))
    ] + [("together", k) for k in range(4)]:
        cohort = ("AC", "CA") if group == "different" else ("AB", "BA")
        for arm in ("DP", "PD", "PD", "DP")[i % 4]:
            plan.append(dict(Group=group, Round=i, Arm=arm, Order=cohort[i % 2],
                             Length=64, Delay=int(group != "together"), Chunk=16, Limit=8))
    return plan


def prepare(folder, mode):
    plan = scenarios(mode)
    folder = folder.resolve()
    folder.mkdir()
    src = folder / "src"
    src.mkdir()
    names = ("go.mod", "go.sum", "cmd/monolith", "validation/quality/corpus.json")
    archive = subprocess.check_output(["git", "archive", RUNTIME, *names], cwd=HERE.parents[2])
    subprocess.run(["tar", "-xf", "-"], cwd=src, input=archive, check=True)
    package = src / "cmd/monolith"
    runtime = package / "monolith.go"
    code, probe, switch = stage.instrument(runtime.read_text(),
        (stage.HERE / "study.go.txt").read_text(), "actor" if mode == "actor" else "P")
    counter = """ copy(e.studyRows[e.studyTick][:],counts[:n])
 e.studyTick++"""
    code = stage.replace(code, counter, "")
    tick = "tick := e.stats.Ticks.Load() + 1"
    code = stage.replace(code, tick, counter + "\n" + tick)
    code = stage.replace(code, "type Engine struct {", "type Engine struct {\n studyMixed int")
    code = stage.replace(code, "type decodeWorkspace struct {",
                         "type decodeWorkspace struct {\n studyMixed int")
    call = "q8MixedHead(executor, w.Logits[:c.Vocab], w.N[:d], head, heads)"
    code = stage.replace(code, call, "w.studyMixed++\n" + call)
    update = "e.stats.WorkspaceFloatBytes.Store(workspace.floatBytes())"
    code = stage.replace(code, update, "e.studyMixed=workspace.studyMixed\n" + update)
    probe = stage.replace(probe, "type studyReceipt struct {",
                          "type studyReceipt struct {\n Mixed int")
    probe = stage.replace(probe, "result.Stats = st", "result.Mixed=e.studyMixed\nresult.Stats = st")
    files = ("monolith.go", "concurrent_study_test.go", "study_switch_test.go")
    for name, source in zip(files, (code, probe, switch)):
        (package / name).write_text(source)
    shutil.copyfile(HERE.parent / "m4-llama-gate-ttft/replay_test.go.txt",
                    package / "gate_parity_test.go")
    (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    subprocess.run(["gofmt", "-w", *files], cwd=package, check=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), sys.argv[2])
