# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Prepare a fresh, test-only checkout for the three-input Q8 study."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
GROUPS = {"eight": "AH", "bos": "AC", "fifteen": "AJ", "single": "A", "default": "AH"}
VECTORS = {"AH": 3, "HA": 3, "AC": 7, "CA": 7}
CROSS = ("DP", "PD", "PD", "DP")


def paths(repo):
    base = Path(repo).resolve() / "validation/performance"
    for folder in ("llama-three-row-screen", "llama-partial-admission",
                   "llama-paired-streams", "llama-prompt-suffix", "llama-inflight-prefill"):
        sys.path.insert(0, str(base / folder))


def digest(path):
    h = sha256()
    with Path(path).open("rb") as f:
        for buf in iter(lambda: f.read(2 << 20), b""):
            h.update(buf)
    return h.hexdigest()


def entry(arm, group, index, order):
    return dict(Group=group, Round=index, Arm=arm, Order=order, Length=64,
                Delay=int(len(order) > 1), Chunk=16, Limit=8)


def plan(which):
    if which == "bits":
        orders = ("AH", "HA", "AC", "CA", "AJ", "JA", "A", "AB", "BA")
        return ([entry(a, "bits", i, order) for i, order in enumerate(orders) for a in "DP"] +
                [entry(a, "default", i, order) for i, order in enumerate(("AH", "HA")) for a in "DP"])
    if which != "actor":
        raise ValueError(which)
    items = [entry(a, "warm", -1, "AH") for a in "DP"]
    keys = list(GROUPS)
    for i in range(8):
        for group in keys[i % 5:] + keys[:i % 5]:
            j = keys.index(group)
            order = GROUPS[group]
            if (i + j) % 2:
                order = order[::-1]
            items.extend(entry(a, group, i, order) for a in CROSS[(i + j) % 4])
    return items


def prepare(folder, which, revision):
    import stage_admission as src

    stage = src.stage
    old = stage.RUNTIME
    try:
        stage.RUNTIME = revision
        stage.prepare(folder, which)
    finally:
        stage.RUNTIME = old
    (folder / "plan.json").write_text(json.dumps(plan(which), indent=2) + "\n")
    package = folder / "src/cmd/monolith"
    switch = package / "study_switch_test.go"
    code = switch.read_text()
    i = code.index("func selectStudy(")
    j = code.index("\n}", i)
    override = """func selectStudy(p studyCase, c *EngineConfig) {
        if p.Arm!="P" && p.Arm!="D"{panic("unexpected trial")}
        c.CoalescePrefill=true
        c.MixedPrefillChunk=2
        if p.Group=="default" {c.MixedPrefillChunk=1}"""
    switch.write_text(code[:i] + override + code[j:])

    runtime = package / "monolith.go"
    code = runtime.read_text()
    replace = stage.stage.replace
    fields = "\nstudyThree bool\nstudyWide int\n"
    if which == "bits":
        fields += "studyCapture []float32\n"
    for name in ("Engine", "kernelExecutor"):
        tag = "type " + name + " struct {"
        code = replace(code, tag, tag + fields)
    tag = "executor := newKernelExecutor(e.Config.KernelWorkers)"
    code = replace(code, tag, tag + "\nexecutor.studyThree=e.studyThree")
    code = replace(code, "sessions == 2 && rows == 2 && q8MixedHead != nil",
                   "sessions == 2 && (rows == 2 || (rows == 3 && e != nil && e.studyThree)) && q8MixedHead != nil")
    code = replace(code, "w.studyMixed++", "w.studyMixed++\nif n==3 {executor.studyWide++}")
    tag = "e.studyMixed = workspace.studyMixed"
    sync = "\ne.studyWide=executor.studyWide"
    if which == "bits":
        check = "if useMixedQ8Head(mixedHead, executor, head, w.N, n, sessions, heads) {"
        code = replace(code, check, """if n==3 && sessions==2 && heads==1 && executor!=nil {
            executor.studyCapture=append(executor.studyCapture,w.N[:d]...)
        }
        """ + check)
        sync += "\ne.studyCapture=executor.studyCapture"
    code = replace(code, tag, tag + sync)
    runtime.write_text(code)

    test = package / "concurrent_study_test.go"
    code = test.read_text()
    tag = "type studyReceipt struct {"
    extra = "\nCap,Wide int\n"
    if which == "bits":
        extra += "Captured int\nActivation string\n"
        tag2 = "m, tok, _ := gateLoad(t)"
        code = replace(code, tag2, tag2 + "\ncheckStudySlots(t,m)")
    code = replace(code, tag, tag + extra)
    code = replace(code, "e.studyDelay = p.Delay", "e.studyDelay = p.Delay\ne.studyThree = p.Arm==\"P\"")
    tag = "result.Mixed = e.studyMixed"
    receipt = "\nresult.Cap=e.Config.MixedPrefillChunk\nresult.Wide=e.studyWide"
    if which == "bits":
        receipt += "\nstoreStudyInput(t, &result, e.studyCapture)"
    code = replace(code, tag, tag + receipt)
    test.write_text(code)
    files = [test, runtime, switch]
    for name in (("route", "inputs", "replay") if which == "bits" else ("route",)):
        file = package / ("study_" + name + "_test.go")
        file.write_text((HERE / (name + "_test.go.txt")).read_text())
        files.append(file)
    subprocess.run(["gofmt", "-w", *(x.name for x in files)], cwd=package, check=True)
    subprocess.run(["go", "test", "-c", "-buildvcs=false", "-trimpath",
                    "-o", "../program.test", "./cmd/monolith"], cwd=folder / "src", check=True)
    record = dict(revision=revision, program=digest(folder / "program.test"),
                  source={x.name: digest(x) for x in files}, plan=digest(folder / "plan.json"))
    (folder / "build.json").write_text(json.dumps(record, indent=2) + "\n")
    print(which, record["program"], flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("repo", type=Path)
    ap.add_argument("revision")
    ap.add_argument("folder", type=Path)
    ap.add_argument("which", choices=("actor", "bits"))
    args = ap.parse_args()
    paths(args.repo)
    prepare(args.folder.resolve(), args.which, args.revision)
