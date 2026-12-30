# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reduce Go 1.27.1 scheduler transitions to anonymous relative intervals."""
from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from .observe import HERE, load, probe, require, sequence
else:
    from observe import HERE, load, probe, require, sequence

TRANSITION = re.compile(
    r'^M=\S+ P=(-?\d+) G=(-?\d+) StateTransition Time=(\d+) GoID=(\d+) (\w+->\w+) Reason="([^"]*)"'
)
ACTIVATE = re.compile(r"^M=\S+ P=-?\d+ G=-?\d+ StateTransition Time=(\d+) ProcID=(\d+) Idle->Running ")
GATE = ".(*kernelExecutor).sendGate "


def transitions(lines):
    # The parsed trace is ordered by time. Keep only the stack for each
    # individual goroutine transition. Other events terminate that stack.
    pending = None
    for line in lines:
        if line.startswith("M="):
            if pending is not None:
                yield (*pending, "".join(stack))
                pending = None
            active = ACTIVATE.match(line)
            if active:
                yield int(active[2]), -1, int(active[1]), -1, "p_active", "", ""
            m = TRANSITION.match(line)
            if m:
                p, g, ns, target, change, reason = m.groups()
                pending = (int(p), int(g), int(ns), int(target), change, reason)
                stack = []
        elif pending is not None and line.startswith("\t") and " @ " in line:
            stack.append(line)
    if pending is not None:
        yield (*pending, "".join(stack))


def reduce_trace(events):
    # A fresh four-worker cohort is created for loading and for each replay.
    # Open a group on a send and close it on the sender's first wait for
    # completion. A partial group never shifts positions in a later group.
    workers = {}
    created = []
    pending = {}
    open_groups = defaultdict(list)
    batches = defaultdict(list)
    owner = None
    activated = {}
    next_on_p = {}
    for p, g, ns, target, change, reason, stack in events:
        if change == "p_active":
            activated[p] = ns
            continue
        # The first runnable-to-running event on the P that parked the
        # dispatcher. A different goroutine consumes this observation too.
        if change == "Runnable->Running" and p in next_on_p:
            receivers = next_on_p.pop(p)
            if target in pending and any(r is pending[target] for r in receivers):
                pending[target][6] = 1
        if change == "NotExist->Runnable" and ".newChannelExecutor " in stack:
            if owner is None:
                owner = g
            require(owner == g and target not in workers, "executor ownership")
            cohort, slot = divmod(len(workers), 4)
            workers[target] = (cohort, slot)
            created.append(
                "select" if ".runEither " in stack else "single" if ".runSingle " in stack else "unknown"
            )
        elif change == "Waiting->Runnable" and GATE in stack and "runtime.chansend1 " in stack:
            require(g == owner and target in workers and target not in pending, "unidentified receiver")
            cohort, slot = workers[target]
            require(cohort > 0 and p >= 0, "wake outside decode")
            record = [slot, ns, None, p, None, -1, 0]
            open_groups[cohort].append(record)
            pending[target] = record
        elif change == "Runnable->Running" and target in pending:
            record = pending.pop(target)
            require(ns >= record[1] and p >= 0, "bad scheduler order")
            record[2] = ns
            record[4] = p
            if record[1] <= activated.get(p, -1) <= ns:
                record[5] = activated[p] - record[1]
        elif change == "Running->Waiting" and g == owner and reason == "chan receive" and GATE in stack:
            cohort = (len(workers) - 1) // 4
            if open_groups[cohort]:
                require(p not in next_on_p, "previous join still open")
                next_on_p[p] = open_groups[cohort]
                batches[cohort].append(open_groups.pop(cohort))
    require(not pending and not next_on_p and not any(open_groups.values()), "unclosed receiver or dispatch")
    require(len(workers) == 4 * (1 + len(list(sequence()))), "wrong worker count")
    for cohort, (batch, arm) in enumerate(sequence(), 1):
        method = "select" if arm in "SD" else "single"
        require(created[cohort * 4 : cohort * 4 + 4] == [method] * 4, "wrong receiver loop")
        groups = []
        for records in batches[cohort]:
            zero = records[0][1]
            groups.append(
                [
                    [
                        slot,
                        ready - zero,
                        start - zero,
                        int(sender == receiver),
                        activated_after,
                        next_after_wait,
                    ]
                    for slot, ready, start, sender, receiver, activated_after, next_after_wait in records
                ]
            )
        yield dict(batch=batch, arm=arm, groups=groups)


def extract(folder):
    trace = folder / "runtime.trace"
    with (folder / "trace-run.jsonl").open() as f:
        last = json.loads(list(f)[-1])
    require(last["event"] == "after" and probe.sha(trace) == last["trace_sha256"], "wrong trace")
    require(probe.command("go", "version") == load(HERE.parent, "T.json")["go"], "trace version")
    with subprocess.Popen(
        ["go", "tool", "trace", "-d=parsed", trace], stdout=subprocess.PIPE, text=True
    ) as proc:
        results = list(reduce_trace(transitions(proc.stdout)))
        require(proc.wait() == 0, "trace parser failed")
    for r in results:
        print(json.dumps(r, separators=(",", ":")))


if __name__ == "__main__":
    extract(Path(sys.argv[1]).resolve())
