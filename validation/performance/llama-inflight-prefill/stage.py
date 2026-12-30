# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage the actor diagnostic in a fresh source export, outside the serving build."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BASE = "137576f30150a4578f3e56d25a9a65979009b3a2"
PAIR = "c62ce5fe4d3990cdf988c99f7621ebad65e7fe7a"


def scenarios(mode):
    def entry(group, i, arm, order, length=64, delay=1):
        return dict(Group=group, Round=i, Arm=arm, Order=order, Length=length,
                    Delay=delay, Chunk=16 if length == 64 else 64, Limit=8)

    if mode in ("D", "P"):
        return [entry("bits", i, mode, order, length) for i, (order, length) in enumerate(
            (("AB", 64), ("BA", 64), ("AC", 64), ("CA", 64), ("AB", 1024)))]
    if mode != "actor":
        raise ValueError("use D, P or actor")
    rows = []
    for group, rounds, delay, orders in (
            ("warm", 1, 1, ("AB", "BA")), ("pair", 8, 1, ("AB", "BA")),
            ("different", 4, 1, ("AC", "CA")), ("together", 2, 0, ("AB", "BA"))):
        for i in range(rounds):
            for arm in ("DP", "PD", "PD", "DP")[i % 4]:
                rows.append(entry(group, i, arm, orders[i % 2], delay=delay))
    return rows


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError("missing or ambiguous probe site " + old)
    return text.replace(old, new)


def instrument(text, probe, mode):
    if mode == "actor":
        switch = '''package main
func selectStudy(p studyCase,c *EngineConfig) {
 if p.Arm!="D" && p.Arm!="P"{panic("arm")}
 c.CoalescePrefill=p.Arm=="P"
}
'''
    else:
        text = replace(text, "type engineRequest struct {",
                       "type engineRequest struct {\n probe studyFingerprints")
        sample = ("id, err := sampleWithBlocked(logits[i*e.Model.Config.Vocab:(i+1)*e.Model.Config.Vocab], "
                  "s.History, s.Request.Sampling, &s.RNG, e.Tokenizer.blockedID())")
        text = replace(text, sample,
                       "s.Request.probe.add(s.Cache,logits[i*e.Model.Config.Vocab:"
                       "(i+1)*e.Model.Config.Vocab],s.Request.Sampling.MaxTokens)\n" + sample)
        probe = replace(probe, "type studyReceipt struct {",
                        "type studyReceipt struct {\n Probe [2]studyFingerprints")
        probe = replace(probe, "result.IDs[i] = gateSHA(ids[i])",
                        "result.Probe[i] = stream.request.probe\nresult.IDs[i] = gateSHA(ids[i])")
        switch = (HERE / "fingerprints.go.txt").read_text().replace("ARM", mode)
        switch = switch.replace("FLAG", "c.CoalescePrefill=true" if mode == "P" else "")
    text = replace(text, "type Engine struct {", """type Engine struct {
 studyDelay,studyTick int
 studyRows [256][2]int""")
    text = replace(text, "for len(sessions) < e.Config.MaxBatch {",
                   """for len(sessions) < e.Config.MaxBatch {
 if e.studyTick<e.studyDelay && len(sessions)==1 {break fill}""")
    text = replace(text, "rotation = (rotation + 1) % n",
                   """rotation = (rotation + 1) % n
 copy(e.studyRows[e.studyTick][:],counts[:n])
 e.studyTick++""")
    return text, probe, switch


def stage(where, mode):
    plan = scenarios(mode)
    where = where.resolve()
    where.mkdir()
    src = where / "src"
    src.mkdir()
    # The paired actor screen used the base tests and the candidate runtime.
    rev = PAIR if mode == "P" else BASE
    files = ("go.mod", "go.sum", "cmd/monolith", "validation/quality/corpus.json")
    archive = subprocess.check_output(["git", "archive", rev, *files], cwd=HERE.parents[2])
    subprocess.run(["tar", "-xf", "-"], cwd=src, input=archive, check=True)
    package = src / "cmd/monolith"
    runtime = package / "monolith.go"
    if mode == "actor":
        runtime.write_bytes(subprocess.check_output(
            ["git", "show", PAIR + ":cmd/monolith/monolith.go"], cwd=HERE.parents[2]))
    code, probe, switch = instrument(runtime.read_text(), (HERE / "study.go.txt").read_text(), mode)
    runtime.write_text(code)
    (package / "concurrent_study_test.go").write_text(probe)
    (package / "study_switch_test.go").write_text(switch)
    shutil.copyfile(HERE.parent / "m4-llama-gate-ttft/replay_test.go.txt",
                    package / "gate_parity_test.go")
    (where / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    subprocess.run(["gofmt", "-w", "monolith.go", "concurrent_study_test.go"],
                   cwd=package, check=True)


if __name__ == "__main__":
    stage(Path(sys.argv[1]), sys.argv[2])
