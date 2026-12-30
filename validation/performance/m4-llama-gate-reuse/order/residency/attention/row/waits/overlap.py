# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""Intersect actual worker wake-up intervals with the owner's completion waits."""

from collections import defaultdict
import gzip
import json
from pathlib import Path
from statistics import mean, median
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import report, scheduler
from order.panel import load, probe, require

# Time inside the 28 layer regions only. The vocabulary projection has no
# closing layer marker and is excluded. Worker starts can overlap each other.
TIMES = (
    "layer",
    "wait",
    "owner_ready",
    "wake_sum",
    "wake_union",
    "wake_and_wait",
    "wake_and_wait_idle",
    "wake_with_one",
    "wake_with_two",
    "wake_with_three",
    "no_worker",
    "no_worker_wake",
    "no_worker_wake_idle",
    "no_worker_preempt",
    "one",
    "two",
    "three",
    "four",
    "local_delay",
    "other_delay",
    "until_active",
    "after_active",
)
COUNTS = ("local_count", "other_count", "idle_count")
COLUMNS = TIMES + COUNTS


def integrate(events, totals):
    """Pass through the events for cross-checking by the original reducer."""
    owner, previous = None, None
    workers, ps, states, labels = set(), {}, {}, {}
    pending = {}
    inside, start, layers = False, None, 0
    span = defaultdict(int)
    for event in events:
        p, issuer, ns, target, change, reason, stack = event
        if inside:
            require(previous <= ns and len(ps) == 4, "incomplete layer chronology")
            dt = ns - previous
            active = sum(states[g] == "Running" for g in workers)
            ready = sum(labels[g] == "wake" for g in workers)
            span["layer"] += dt
            span["wake_sum"] += dt * ready
            if ready:
                span["wake_union"] += dt
            if labels[owner] == "join":
                span["owner_ready"] += dt
            if labels[owner] == "wait":
                span["wait"] += dt
                if ready:
                    span["wake_and_wait"] += dt
                    if "Idle" in ps.values():
                        span["wake_and_wait_idle"] += dt
                    if active:
                        span[("wake_with_one", "wake_with_two", "wake_with_three")[active - 1]] += dt
                span[("no_worker", "one", "two", "three", "four")[active]] += dt
                if not active:
                    if ready:
                        span["no_worker_wake"] += dt
                        if "Idle" in ps.values():
                            span["no_worker_wake_idle"] += dt
                    elif any(labels[g] == "preempt" for g in workers):
                        span["no_worker_preempt"] += dt
        if change == "processor":
            old, new = reason.split("->")
            require(ps.get(p, "Undetermined") == old, "missing processor transition")
            ps[p] = new
            if old == "Idle" and new == "Running":
                for _, _, idle in pending.values():
                    if p in idle and idle[p] is None:
                        idle[p] = ns
        elif change == "Begin":
            require(issuer == owner and len(workers) == 4 and not inside, "wrong layer begin")
            inside, start = True, ns
        elif change == "End":
            require(inside and issuer == owner and ns >= start and not pending, "wrong layer end")
            layers += 1
            if layers % 28 == 0:
                totals.append([span[k] for k in COLUMNS])
                span.clear()
            inside = False
        elif change == "NotExist->Runnable" and ".newKernelExecutor " in stack and scheduler.RUN in stack:
            owner = issuer
            workers.add(target)
            states[owner], labels[owner] = "Running", ""
            states[target], labels[target] = "Runnable", ""
        elif target in states:
            old, new = change.split("->")
            require(states[target] == old, "missing goroutine transition")
            # Go may restate a goroutine's current state across trace
            # generations. This does not start or end a wake interval.
            if old == new:
                previous = ns
                yield event
                continue
            label = ""
            if target == owner:
                if (
                    new == "Waiting"
                    and scheduler.PARALLEL in stack
                    and (reason == "chan receive" or "(*WaitGroup).Wait " in stack)
                ):
                    label = "wait"
                elif new == "Runnable" and labels[owner] == "wait":
                    require(issuer in workers and scheduler.RUN in stack, "wrong join issuer")
                    label = "join"
            elif new == "Waiting" and reason == "chan receive" and scheduler.RUN in stack:
                label = "park"
            elif new == "Runnable" and labels[target] == "park" and scheduler.PARALLEL in stack:
                require(issuer == owner and "runtime.chansend1 " in stack, "wrong wake issuer")
                label = "wake"
                if inside:
                    # The P on which the worker will resume is only known
                    # later. Save the first activation of every P idle now.
                    require(target not in pending and ps[p] == "Running", "bad job wake")
                    pending[target] = (ns, p, {k: None for k, v in ps.items() if v == "Idle"})
            elif new == "Running" and labels[target] == "wake" and inside:
                ready_at, sender, idle = pending.pop(target)
                if p in idle:
                    at = idle[p]
                    require(at is not None and ready_at <= at <= ns, "missing activation")
                    span["until_active"] += at - ready_at
                    span["after_active"] += ns - at
                    span["idle_count"] += 1
                else:
                    cohort = "local" if p == sender else "other"
                    span[cohort + "_count"] += 1
                    span[cohort + "_delay"] += ns - ready_at
            elif change == "Running->Runnable" and scheduler.RUN in stack:
                label = "preempt"
            states[target], labels[target] = new, label
        previous = ns
        yield event
    require(not inside and layers and layers % 28 == 0, "missing layer")


def check(row, frame, wall):
    require(len(row) == len(COLUMNS) and all(type(x) is int and x >= 0 for x in row), "bad overlap column")
    d = dict(zip(COLUMNS, row))
    require(
        0 < d["wait"] <= d["layer"] <= wall
        and d["wait"] + d["owner_ready"] <= d["layer"]
        and d["layer"] >= d["wake_union"] >= d["wake_and_wait"]
        and d["wake_union"] <= d["wake_sum"] <= 4 * d["wake_union"]
        and d["wait"] == sum(d[k] for k in ("no_worker", "one", "two", "three", "four"))
        and d["no_worker_wake_idle"] <= d["no_worker_wake"] <= d["wake_and_wait"] <= d["wait"]
        and d["no_worker_wake_idle"] <= d["wake_and_wait_idle"] <= d["wake_and_wait"]
        and d["wake_and_wait"]
        == sum(d[k] for k in ("no_worker_wake", "wake_with_one", "wake_with_two", "wake_with_three"))
        and all(d["wake_with_" + name] <= d[name] for name in ("one", "two", "three"))
        and d["no_worker_wake"] + d["no_worker_preempt"] <= d["no_worker"],
        "invalid overlaps",
    )
    # Only the head follows the 28 layers. Match the exact prefix of
    # channel wake records and of owner waits. A job that never parked
    # contributes no wake, so the final group can have 0 to 4 entries.
    n = sum(d[k] for k in COUNTS)
    wakes = frame["wake"][:n]
    joins = frame["join"]
    require(
        0 <= len(frame["wake"]) - n <= 4
        and d["wake_sum"] == sum(w[1] for w in wakes)
        and d["wake_sum"] == sum(d[k] for k in ("local_delay", "other_delay", "until_active", "after_active"))
        and d["local_count"] == sum(w[2] for w in wakes)
        and d["local_delay"] == sum(w[1] for w in wakes if w[2])
        and d["idle_count"] <= sum(w[3] for w in wakes)
        and any(
            d["wait"] == sum(w[1] for w in joins[:i]) and d["owner_ready"] == sum(w[2] for w in joins[:i])
            for i in range(len(joins), max(-1, len(joins) - 5), -1)
        ),
        "layer accounting does not match the trace prefix",
    )
    return d


def digest(key):
    with gzip.open(HERE / key / "journal.jsonl.gz", "rt") as f:
        last = json.loads(list(f)[-1])
    require(last["event"] == "after" and report.sha(last["trace_sha256"]), "no matching trace")
    return last["trace_sha256"]


def extract(key, folder):
    path = folder / "runtime.trace"
    require(key in ("K", "R", "V") and probe.sha(path) == digest(key), "wrong trace")
    require(probe.command("go", "version") == scheduler.pair.manifests("Z")["Z"]["go"], "trace version")
    records = report.read(key)[1]
    expected = [frame for r in records for frame in r["events"]]
    totals = []
    with subprocess.Popen(
        ["go", "tool", "trace", "-d=parsed", path], stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            events = scheduler.parse(proc.stdout, processors=True)
            actual = scheduler.reduce_trace(integrate(events, totals), len(expected))
            require(actual == expected and proc.wait() == 0, "source trace mismatch")
        finally:
            proc.stdout.close()
    raw = dict(key=key, trace=digest(key), columns=list(COLUMNS), steps=totals)
    summarize(key, raw, records)
    return raw


def summarize(key, raw, records):
    require(
        raw["key"] == key
        and raw["trace"] == digest(key)
        and raw["columns"] == list(COLUMNS)
        and len(raw["steps"]) == len(records) * 7,
        "wrong overlap journal",
    )
    mixed = defaultdict(list)
    for i, r in enumerate(records):
        for j, frame in enumerate(r["events"]):
            d = check(raw["steps"][7 * i + j], frame, r["sample"]["ns"][j])
            if r["cell"] == "dual" and r["kind"] == "mixed":
                mixed[r["arm"]].append(d)
    require(len(mixed) == 4 and all(len(group) == 28 for group in mixed.values()), "unbalanced collection")
    return {
        arm: dict(
            steps=len(group),
            counts={k: sum(d[k] for d in group) for k in COUNTS},
            mean_ns={k: mean(d[k] for d in group) for k in TIMES},
            median_ns={k: median(d[k] for d in group) for k in TIMES},
        )
        for arm, group in mixed.items()
    }


def score(root=HERE / "overlap"):
    result = {}
    for key in ("R", "V", "K"):
        filename = key + ".json"
        raw = load(root, filename)
        stats = summarize(key, raw, report.read(key)[1])
        result[key] = dict(sha256=probe.sha(root / filename), arms=stats)
    return result


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(extract(sys.argv[1], Path(sys.argv[2])), separators=(",", ":")))
    else:
        print(json.dumps(score(), indent=2))
