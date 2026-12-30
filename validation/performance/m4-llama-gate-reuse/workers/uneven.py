# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Ordinary controls and a separate assignment witness."""
import subprocess
import sys
from pathlib import Path
from diagnostic import HERE, PARENT, build, load, probe, replace, tag
from ac.experiment import CALL
from resident import phase


def instrument(src, arm):
    root = src/"cmd/monolith"
    main = root/"monolith.go"
    plan = root/"slot_plan.go"
    plan.write_bytes((HERE/"plan.go.txt").read_bytes())
    files = [main, plan]
    code = replace(main.read_text(), "type decodeWorkspace struct {",
                   "type decodeWorkspace struct {\n split slotPlan")
    anchor = "w.projectGroupedGateUp(executor, &m.Blocks[l])"
    code = replace(code, anchor, "if l == 0 { w.split = slotPlan{} }\n"+anchor)
    code = replace(code, CALL, """
        w.split.active = b.Gate.Rows == 8192 && b.Gate.Cols == 3072 && e != nil && e.workers == 4
        if w.split.active { w.split.begin(UNEVEN) }
        """.replace("UNEVEN", "false" if arm == "E" else "true")+CALL+"""
        if w.split.active { w.split.observe() }
        """)
    anchor = "tiles := b.Gate.Rows / (4 * 32)"
    code = replace(code, anchor, """if w.split.active {
        if hi != lo+1 { panic("not a single slot") }
        a,b := w.split.cuts[lo], w.split.cuts[hi]
        start := time.Now()
        linearQ4Range(&gate,a,b)
        linearQ4Range(&up,a,b)
        w.split.elapsed[lo] = time.Since(start).Nanoseconds()
        return
    }
    """+anchor)
    if arm == "V":
        fixture = root/"fixed_resident_test.go"
        files.append(fixture)
        code = replace(code, "type kernelExecutor struct {", "type kernelExecutor struct {\n counts *[2]int")
        code = replace(code, CALL, CALL+"""
            if e.counts != nil && w.split.active {
                e.counts[0]++
                if w.split.cuts != [5]int{0,64,128,192,256} { e.counts[1]++ }
            }""")
        f = replace(fixture.read_text(), "type trialSample struct {", "type trialSample struct {\n Counts [7][2]int")
        f = replace(f, "start := time.Now()", "r.e.counts = &sample.Counts[step]\n start := time.Now()")
        fixture.write_text(replace(f, "runtime.ReadMemStats(&after)", "r.e.counts = nil\n runtime.ReadMemStats(&after)"))
    main.write_text(code)
    subprocess.run(["gofmt", "-w", *files], check=True)
    return dict(arm=arm, files={p.name:probe.sha(p) for p in files})


def race(folder, arm):
    with phase.fixed.staged_sources(revision) as (src, _):
        test = "cmd/monolith/qwen_qkv_test.go"
        text = subprocess.check_output(["git","show","661d532c529f5143350c803eb387dbfddc191ef6:"+test], cwd=PARENT,text=True)
        anchor = "work.projectGroupedGateUp(e, &blocks[pass])"
        if arm == "W":
            tag(src)
            text = replace(text, anchor, "var trace traceStep\ne.trace=&trace\n"+anchor+"\ne.trace=nil")
        else:
            instrument(src, arm)
            text = replace(text, anchor, """work.split.cost = [4]int64{200,100,120,125}
            """+anchor+"""
            if work.split.active && work.split.cuts != [5]int{0,LOW,128,192,256} {
                t.Fatal("wrong cuts",work.split.cuts)
            }""".replace("LOW", "64" if arm=="E" else "60"))
            text += (HERE/"plan_test.go.txt").read_text()
        if probe.sha(src/"cmd/monolith/monolith.go") != load(folder,arm+".json")["diagnostic"].get(
                "files",load(folder,arm+".json")["diagnostic"])["monolith.go"]:
            raise ValueError("overlay drift")
        (src/test).write_text(text)
        print("race", arm, flush=True)
        subprocess.run(["go","test","-race","-count=3","-run","Test((Qwen|Llama).*GroupedProjection|SlotPlan)",
                        "./cmd/monolith"], cwd=src, check=True,
                       env=dict(probe.isolated_go_environment(), CGO_ENABLED="1"))


if __name__ == "__main__":
    revision = load(PARENT,"B.json")["revision"]
    folder = Path(sys.argv[1]).resolve()
    for arm in "EUV":
        build(revision, folder, arm, instrument=lambda src: instrument(src, arm))
    for arm in "WEUV":
        race(folder, arm)
