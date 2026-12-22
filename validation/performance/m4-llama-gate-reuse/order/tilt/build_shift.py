# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Make a single signed adjustment to the two interior odd boundaries."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from prepare import REV, build, overlay, probe, race, replace


def instrument(src, mode):
    base = "N" if mode == "T" else "F"
    result = overlay(src, base)
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    fixture = root / "fixed_resident_test.go"
    files = [main, fixture]
    text = replace(
        fixture.read_text(), "type trialRequest struct {", "type trialRequest struct {\n Shift int"
    )
    text = replace(
        text,
        "reply(r.decode(t))",
        """if req.Shift < -1 || req.Shift > 1 { t.Fatal("invalid shift") }
        r.work.shift = req.Shift
        reply(r.decode(t))
        r.work.shift = 0""",
    )
    fields = "shift int"
    note = ""
    code = main.read_text()
    if mode == "G":
        queue = root / "order_dispatch.go"
        files.append(queue)
        queue.write_text(
            replace(
                queue.read_text(),
                "e.collect(sent)",
                """e.joined[e.gateIndex] = time.Since(sent).Nanoseconds()
        e.collect(sent)""",
            )
        )
        code = replace(
            code,
            "type kernelExecutor struct {",
            """type kernelExecutor struct {
            joined [28]int64
            assigned [28][4]int""",
        )
        fields += "\n slots [4]struct { count int; _ [120]byte }"
        note = "w.slots[lo].count = end - start"
        code = replace(
            code,
            "e.sendGate(w.gateUpFn)",
            """e.sendGate(w.gateUpFn)
            for i := range w.slots { e.assigned[e.gateIndex-1][i] = w.slots[i].count }""",
        )
        text = replace(
            text,
            "type trialSample struct {",
            """type trialSample struct {
            Joined [7][28]int64
            Assigned [7][28][4]int""",
        )
        text = replace(
            text,
            "r.e.trace = nil",
            """sample.Joined[step] = r.e.joined
            sample.Assigned[step] = r.e.assigned
            r.e.trace = nil""",
        )
    code = replace(code, "type decodeWorkspace struct {", "type decodeWorkspace struct {\n" + fields)
    anchor = "tiles := b.Gate.Rows / (4 * 32)"
    code = replace(
        code,
        anchor,
        """if b.Gate.Rows == 8192 && b.Gate.Cols == 3072 {
        start := lo*64 - (lo&1)*w.shift
        end := hi*64 - (hi&1)*w.shift
        linearQ4Range(&gate,start,end)
        linearQ4Range(&up,start,end)
        """
        + note
        + """
        return
    }
    """
        + anchor,
    )
    main.write_text(code)
    fixture.write_text(text)
    subprocess.run(["gofmt", "-w", *files], check=True)
    race(src, base, shifts=True)
    result["mode"] = mode
    result["files"].update({p.name: probe.sha(p) for p in files})
    return result


if __name__ == "__main__":
    for mode in "GT":
        print("building", mode, flush=True)
        build(REV, Path(sys.argv[1]).resolve(), mode, instrument=lambda src: instrument(src, mode))
