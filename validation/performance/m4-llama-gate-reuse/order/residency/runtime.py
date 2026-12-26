# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Collect an independent Go test trace on T and retain anonymous worker transitions."""

import json
from pathlib import Path
import subprocess
import sys
import time

if __package__:
    from . import collect
else:
    import collect
from order.channels.runtime.observe import TraceResident
from order.channels.runtime.extract import transitions
from order.panel import check, END, FILES, SIG, host, load, probe, require, wait_for_memory

HERE = collect.HERE


def observe(folder, model, *, study=collect):
    collect.stable(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    require(probe.sha(folder / "snapshots/1-1024.bin") == END["file_sha256"], "snapshot changed")
    t = load(study.HERE, "T.json")
    require(probe.command("go", "version") == t["go"], "trace toolchain")
    require(probe.sha(folder / "T") == t["binary_sha256"], "wrong T executable")
    initial = wait_for_memory()
    start = time.monotonic_ns()
    with (folder / "trace-run.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            nonlocal initial
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            if event == "ready":
                require(row["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
                initial = row["memory"]
            check(row, initial, collect.settle.AC)
            return row["offset"]

        def hold(offset, seconds):
            while True:
                time.sleep(2)
                if save("hold") - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial, binary=t["binary_sha256"]), 30)
        save("load")
        print("loading traced resident", flush=True)
        with (folder / "trace.log").open("xb") as log:
            child = TraceResident(folder, model, log)
            try:
                hello = child.receive(240)
                require(
                    hello["shape"] == [28, 3072, 24, 8, 128]
                    and hello["workers"] == 4
                    and hello["format"] == "f16"
                    and not hello["instrumented"],
                    "wrong resident",
                )
                loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "KV drift")
                hold(save("ready", loaded=loaded), 10)
                for batch, arm in study.trace_sequence():
                    s = child.request("decode", arm=arm)
                    save("sample", batch=batch, arm=arm, sample=s)
                    study.validate("T", arm, "I", s)
                parent = child.request("verify")
                require(parent == END["endpoint"], "changed parent")
                require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "trace exit")
            finally:
                child.stop()
        save("after", parent=parent, trace_sha256=probe.sha(folder / "runtime.trace"))


def reduce_events(events, sequence):
    """Match queue waits by goroutine. Buffered and polled jobs need no wakeup."""
    workers, last_active, waiting, pending = {}, {}, set(), {}
    rows = [dict(batch=b, arm=a, waits=[0] * 4, closed=[0] * 4, events=[]) for b, a in sequence]
    owner = None
    for p, g, ns, target, change, reason, stack in events:
        if change == "p_active":
            last_active[p] = ns
            continue
        if change == "NotExist->Runnable" and ".newResidencyExecutor " in stack:
            if owner is None:
                owner = g
            require(owner == g and target not in workers, "ambiguous worker creation")
            cohort, slot = divmod(len(workers), 4)
            require(cohort <= len(rows), "extra cohort")
            workers[target] = (cohort, slot)
            expected = cohort and rows[cohort - 1]["arm"] in "WB" and slot < 3
            method = ".runWindow " if expected else ".run "
            require("(*kernelExecutor)" + method in stack, "wrong receiver")
            continue
        if target not in workers:
            continue
        cohort, slot = workers[target]
        if not cohort:  # Loader pool, before the first replay.
            continue
        row = rows[cohort - 1]
        # Go 1.27 may omit the runtime frame for close(e.jobs). The owner
        # closes exactly one channel in this method after all dispatches join.
        closing = "(*kernelExecutor).close " in stack or "runtime.closechan " in stack
        if change == "Running->Waiting" and reason == "chan receive":
            require(target not in waiting and target not in pending, "overlapping waits")
            waiting.add(target)
            row["waits"][slot] += 1
        elif change == "Waiting->Runnable" and target in waiting:
            waiting.remove(target)
            require(g == owner and target not in pending, "unidentified sender")
            if closing:
                require("(*kernelExecutor).parallel " not in stack, "ambiguous shutdown")
                row["closed"][slot] += 1
                continue
            require(
                "runtime.chansend1 " in stack and "(*kernelExecutor).parallel " in stack, "unexpected send"
            )
            require(p >= 0 and not row["closed"][slot], "send after close")
            phase = "other"
            if ".projectGroupedGateUp " in stack:
                phase = "gate"
            elif ".projectLlamaQKV " in stack or ".projectAndAttend " in stack:
                phase = "chain"
            pending[target] = (ns, p, phase)
        elif change == "Waiting->Runnable" and ("(*kernelExecutor).parallel " in stack or closing):
            raise ValueError("unmatched queue wakeup")
        elif change == "Runnable->Running" and target in pending:
            ready, issuer, phase = pending.pop(target)
            require(p >= 0 and ready <= ns, "invalid wakeup")
            active = last_active.get(p, -1)
            offset = active - ready if ready <= active <= ns else -1
            row["events"].append([slot, phase, ns - ready, int(p == issuer), offset])
    require(not waiting and not pending, "incomplete wait or wakeup")
    require(len(workers) == 4 * (1 + len(rows)), "missing worker cohort")
    return rows


def extract(folder, *, study=collect):
    trace = folder / "runtime.trace"
    with (folder / "trace-run.jsonl").open() as f:
        last = json.loads(list(f)[-1])
    require(last["event"] == "after" and probe.sha(trace) == last["trace_sha256"], "wrong trace")
    require(probe.command("go", "version") == load(study.HERE, "T.json")["go"], "trace version")
    with subprocess.Popen(
        ["go", "tool", "trace", "-d=parsed", trace], stdout=subprocess.PIPE, text=True
    ) as proc:
        rows = reduce_events(transitions(proc.stdout), study.trace_sequence())
        require(proc.wait() == 0, "trace parser failed")
    for row in rows:
        print(json.dumps(row, separators=(",", ":")))


if __name__ == "__main__":
    if sys.argv[1] == "observe":
        observe(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve())
    elif sys.argv[1] == "extract":
        extract(Path(sys.argv[2]).resolve())
    else:
        raise SystemExit("use observe OUT MODEL or extract OUT")
