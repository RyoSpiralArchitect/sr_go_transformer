# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Toggle whether the fourth Gate/Up slice runs on the dispatching goroutine."""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from prepare import REV, build, overlay, probe, race, replace


def instrument(src, mode):
    timed = mode == "T"
    base = "N" if timed else "F"
    result = overlay(src, base)
    root = src / "cmd/monolith"
    main = root / "monolith.go"
    queue = root / "order_dispatch.go"
    fixture = root / "fixed_resident_test.go"
    code = replace(
        main.read_text(),
        "type kernelExecutor struct {",
        """type kernelExecutor struct {
        caller bool""",
    )
    text = replace(
        fixture.read_text(), "type trialRequest struct {", "type trialRequest struct {\n Caller bool"
    )
    text = replace(
        text,
        "reply(r.decode(t))",
        """r.e.caller = req.Caller
        reply(r.decode(t))
        r.e.caller = false""",
    )
    send = replace(
        queue.read_text(),
        "order := e.plan[e.gateIndex]",
        """order := e.plan[e.gateIndex]
        count := 4
        if e.caller { count = 3 }""",
    )
    send = replace(send, "range order {\n\t\tr := int(region)", "range order[:count] {\n\t\tr := int(region)")
    direct = "fn(r, r+1)"
    if not timed:
        direct = "e.deliveries[3].invoke(4, kernelJob{lo:r, hi:r+1, fn:fn})"
        code = replace(code, "caller bool", "caller bool\n joined [28]int64")
        text = replace(text, "type trialSample struct {", "type trialSample struct {\n Joined [7][28]int64")
        text = replace(text, "r.e.trace = nil", "sample.Joined[step] = r.e.joined\n r.e.trace = nil")
        send = replace(
            send,
            "e.collect(sent)",
            """e.joined[e.gateIndex] = time.Since(sent).Nanoseconds()
        e.collect(sent)""",
        )
    send = replace(
        send,
        "for i := 0; i < 4; i++ {",
        """if e.caller {
        r := int(order[3])
        """
        + direct
        + """
    }
    for i := 0; i < count; i++ {""",
    )
    queue.write_text(send)
    main.write_text(code)
    fixture.write_text(text)
    paths = [main, fixture, queue]
    subprocess.run(["gofmt", "-w", *paths], check=True)
    race(src, base, caller=True)
    result["mode"] = mode
    result["files"].update({p.name: probe.sha(p) for p in paths})
    return result


if __name__ == "__main__":
    for mode in "GT":
        print("building", mode, flush=True)
        build(REV, Path(sys.argv[1]).resolve(), mode, instrument=lambda src: instrument(src, mode))
