# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Match true blocking wakes in Go trace v1.27.1, preserving overlap."""

import gzip
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.channels.runtime.extract import ACTIVATE, TRANSITION
from order.residency.attention.row.waits.reference import probe, require, pair

REGION = re.compile(
    r'^M=\S+ P=(-?\d+) G=(\d+) Region(Begin|End) Time=(\d+) Task=\d+ Type="monolith.prefill_layer"'
)
RUN = "(*kernelExecutor).run "
PARALLEL = "(*kernelExecutor).parallel "
PROCESSOR = re.compile(r"^M=\S+ P=-?\d+ G=-?\d+ StateTransition Time=(\d+) ProcID=(\d+) (\w+->\w+) ")


def parse(lines, *, processors=False):
    pending = None
    stack = []
    for line in lines:
        if line.startswith("M="):
            if pending is not None:
                yield (*pending, "".join(stack))
                pending = None
            m = REGION.match(line)
            if m:
                yield int(m[1]), int(m[2]), int(m[4]), -1, m[3], "", ""
                continue
            if processors and (proc := PROCESSOR.match(line)):
                yield int(proc[2]), -1, int(proc[1]), -1, "processor", proc[3], ""
            active = ACTIVATE.match(line)
            if active:
                yield int(active[2]), -1, int(active[1]), -1, "p_active", "", ""
                continue
            m = TRANSITION.match(line)
            if m:
                p, g, ns, target, change, reason = m.groups()
                pending = (int(p), int(g), int(ns), int(target), change, reason)
                stack = []
        elif pending is not None and line.startswith("\t") and " @ " in line:
            stack.append(line)
    if pending is not None:
        yield (*pending, "".join(stack))


def reduce_trace(events, expected):
    """The owner and four workers span the whole decode panel."""
    workers, idle, waiting, pending = {}, {}, {}, {}
    owner = None
    total = 0
    inside = False
    frames = []
    current = None
    closed = set()
    closing = False
    for p, g, ns, t, change, reason, stack in events:
        if change == "p_active":
            idle[p] = ns
            continue
        if change == "NotExist->Runnable" and ".newKernelExecutor " in stack and RUN in stack:
            if owner is None:
                owner = g
            require(owner == g and t not in workers and len(workers) < 4, "ambiguous worker creation")
            workers[t] = len(workers)
            continue
        if change in ("Begin", "End"):
            require(len(workers) == 4 and owner == g and not closed, "layer owner")
            if change == "Begin":
                require(not inside, "overlapping layers")
                if total % 28 == 0:
                    current = dict(wake=[], join=[], preempt=[])
                    frames.append(current)
                inside = True
            else:
                require(inside, "layer without begin")
                total += 1
                inside = False
            continue
        if t not in workers and t != owner:
            continue
        is_worker = t in workers
        if t == owner and change == "Running->Waiting" and "(*kernelExecutor).close " in stack:
            require(PARALLEL not in stack and t not in waiting and not closing, "shutdown overlap")
            closing = True
            continue
        if t == owner and closing and change == "Waiting->Runnable":
            require(g in workers and RUN in stack and "(*WaitGroup).Done " in stack, "wrong shutdown join")
            closing = False
            continue
        if change == "Running->Waiting":
            if is_worker and reason == "chan receive" and RUN in stack:
                require(t not in waiting and t not in pending, "duplicate worker park")
                waiting[t] = ns
            elif (
                not is_worker
                and PARALLEL in stack
                and (reason == "chan receive" or "(*WaitGroup).Wait " in stack)
            ):
                require(
                    current is not None and t not in waiting and t not in pending, "unexpected owner park"
                )
                waiting[t] = ns
        elif change == "Waiting->Runnable" and t in waiting:
            start = waiting.pop(t)
            require(t not in pending and ns >= start and p >= 0, "wake state")
            if is_worker:
                if "(*kernelExecutor).close " in stack or "runtime.closechan " in stack:
                    require(owner == g and PARALLEL not in stack, "ambiguous close")
                    closed.add(t)
                    continue
                require(
                    owner == g and PARALLEL in stack and "runtime.chansend1 " in stack, "unknown worker wake"
                )
                kind, slot = "wake", workers[t]
            else:
                require(g in workers and RUN in stack, "unknown completion")
                kind, slot = "join", workers[g]
            require(current is not None and not closed, "wake outside decode")
            pending[t] = (ns, p, current, kind, slot, ns - start)
        elif change == "Waiting->Runnable" and (
            (is_worker and PARALLEL in stack) or (not is_worker and g in workers and RUN in stack)
        ):
            raise ValueError("unmatched wake")
        elif (
            change == "Running->Runnable"
            and current is not None
            and ((is_worker and RUN in stack) or (not is_worker and PARALLEL in stack))
        ):
            require(t not in pending and t not in waiting, "bad preemption")
            pending[t] = (ns, p, current, "preempt", workers.get(t, 4), 0)
        elif change == "Runnable->Running" and t in pending:
            ready, issuer, frame, kind, slot, parked = pending.pop(t)
            require(ns >= ready and p >= 0, "invalid resume")
            delay = ns - ready
            if kind == "wake":
                active = idle.get(p, -1)
                frame["wake"].append([slot, delay, int(p == issuer), int(ready <= active <= ns)])
            elif kind == "join":
                frame["join"].append([slot, parked, delay])
            else:
                frame["preempt"].append([slot, delay])
    require(not waiting and not pending and not inside and not closing, "unclosed scheduler interval")
    require(
        len(workers) == 4 and total == 28 * expected and len(frames) == expected,
        "wrong layer or worker count",
    )
    return frames


def extract(folder, expected):
    final = json.loads((folder / "journal.jsonl").read_text().splitlines()[-1])
    path = folder / "runtime.trace"
    require(final["event"] == "after" and probe.sha(path) == final["trace_sha256"], "wrong trace")
    require(probe.command("go", "version") == pair.manifests("Z")["Z"]["go"], "trace version")
    with subprocess.Popen(
        ["go", "tool", "trace", "-d=parsed", path], stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            frames = reduce_trace(parse(proc.stdout), expected)
            require(proc.wait() == 0, "trace parser failed")
        finally:
            proc.stdout.close()
    with (
        (folder / "events.jsonl.gz").open("xb") as file,
        gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as compressed,
    ):
        for record in frames:
            compressed.write(json.dumps(record, separators=(",", ":")).encode() + b"\n")
    print(len(frames), {k: sum(len(f[k]) for f in frames) for k in frames[0]})


if __name__ == "__main__":
    extract(Path(sys.argv[1]), int(sys.argv[2]))
