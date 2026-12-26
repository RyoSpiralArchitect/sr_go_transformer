# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Tag actual dequeuers independently of their output slices."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from crossover.build import PARENT, build, load, overlay, probe, replace


def tag(src):
    overlay(src)
    root = src/"cmd/monolith"
    main, clocks = root/"monolith.go", root/"critical_path.go"
    code = replace(main.read_text(), "\t\t\tgo e.run()", "\t\t\tgo e.run(i)")
    code = replace(code, "func (e *kernelExecutor) run()", "func (e *kernelExecutor) run(id int)")
    code = replace(code, "job.lane.measure(job)", "job.lane.id = id\njob.lane.measure(job)")
    code = replace(code, "s = &e.trace.Gate", """s = &e.trace.Gate
        for k := 0; k < workers; k++ {
            c := &e.lanes[k]
            e.trace.Layers[s.Calls][k] = [4]int64{int64(c.id), c.cpu,
                c.end.Sub(c.start).Nanoseconds(), c.end.Sub(begin).Nanoseconds()}
        }""")
    main.write_text(code)
    text = replace(clocks.read_text(), "type callback struct {", "type callback struct {\n id int")
    text = replace(text, "type span struct {", "type span struct {\n Worker [4][4]int64")
    text = replace(text, "type traceStep struct{", "type traceStep struct{ Layers [28][4][4]int64;")
    text = replace(text, "s.AllCPU += lane.cpu", """s.AllCPU += lane.cpu
        w := &s.Worker[lane.id]
        w[0]++
        w[1] += lane.cpu
        w[2] += lane.end.Sub(lane.start).Nanoseconds()""")
    clocks.write_text(replace(text, "s.Calls++", "s.Worker[last.id][3]++\n s.Calls++"))
    subprocess.run(["gofmt", "-w", main, clocks], check=True)
    return {p.name: probe.sha(p) for p in (main, clocks, root/"fixed_resident_test.go",
                                            src/"internal/threadclock/clock.go")}


if __name__ == "__main__":
    build(load(PARENT, "B.json")["revision"], Path(sys.argv[1]).resolve(), "W",
          instrument=tag, thread_clocks=True)
