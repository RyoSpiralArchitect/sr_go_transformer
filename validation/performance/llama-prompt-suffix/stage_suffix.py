# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build a test-only source tree for the paired prompt suffix probes."""

import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "llama-inflight-prefill"))
import stage

CANDIDATE = "24778cd3310c43c196efaaede66aa842029c5452"


def scenarios(mode):
    if mode == "bits":
        return [dict(p, Arm="T") for p in stage.scenarios("P")]
    if mode != "actor":
        raise ValueError("use actor or bits")
    return [dict(p, Arm={"D": "P", "P": "T"}[p["Arm"]]) for p in stage.scenarios("actor")]


def prepare(folder, mode):
    if mode not in ("actor", "bits", "screen", "server"):
        raise ValueError("use actor, bits, screen or server")
    folder = folder.resolve()
    folder.mkdir()
    src = folder / "src"
    src.mkdir()
    paths = ("go.mod", "go.sum", "cmd/monolith", "validation/quality/corpus.json")
    archive = subprocess.check_output(["git", "archive", stage.PAIR, *paths], cwd=HERE.parents[2])
    subprocess.run(["tar", "-xf", "-"], cwd=src, input=archive, check=True)
    if mode != "screen":
        patch = gzip.decompress((HERE / "candidate.patch.gz").read_bytes())
        subprocess.run(["git", "apply", "--no-index", "-"], cwd=src, input=patch, check=True)
    if mode == "server":
        return
    package = src / "cmd/monolith"
    shutil.copyfile(HERE.parent / "m4-llama-gate-ttft/replay_test.go.txt",
                    package / "gate_parity_test.go")
    if mode == "screen":
        shutil.copyfile(HERE / "suffix_test.go.txt", package / "suffix_screen_test.go")
        return
    plan = scenarios(mode)
    runtime = package / "monolith.go"
    tmpl = (stage.HERE / "study.go.txt").read_text()
    code, probe, switch = stage.instrument(runtime.read_text(), tmpl,
                                            "actor" if mode == "actor" else "P")
    # Capture effective per-request counts after splitting the last chunk.
    record = """ copy(e.studyRows[e.studyTick][:],counts[:n])
 e.studyTick++"""
    code = stage.replace(code, record, "")
    tick = "tick := e.stats.Ticks.Load() + 1"
    code = stage.replace(code, tick, record + "\n" + tick)
    if mode == "actor":
        code = stage.replace(code, "type EngineConfig struct {",
                             "type EngineConfig struct {\n studySplit bool")
        line = "shared := sharedPromptRows(chunks[0], chunks[1], wantLogits[0], wantLogits[1])"
        code = stage.replace(code, line, line + """
            if !e.Config.studySplit && (wantLogits[0] || wantLogits[1]) {
                shared = 0
            }""")
        switch = """package main
func selectStudy(p studyCase,c *EngineConfig) {
 if p.Arm!="P" && p.Arm!="T"{panic("arm")}
 c.CoalescePrefill=true
 c.studySplit=p.Arm=="T"
}
"""
    else:
        switch = stage.replace(switch, '"P"', '"T"')
    runtime.write_text(code)
    (package / "concurrent_study_test.go").write_text(probe)
    (package / "study_switch_test.go").write_text(switch)
    (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    subprocess.run(["gofmt", "-w", "monolith.go", "concurrent_study_test.go",
                    "study_switch_test.go"], cwd=package, check=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), sys.argv[2])
