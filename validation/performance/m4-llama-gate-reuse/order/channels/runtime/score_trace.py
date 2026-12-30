# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check all traced signatures and replay only complete wakeup groups."""
import gzip
import json
from pathlib import Path
import sys

if __package__:
    from . import observe
else:
    import observe
from order.channels.score_channels import distribution
from order.panel import require, check, END, probe, load

HERE = observe.HERE


def read(rows):
    stream = iter(rows)
    before = next(stream)
    require(
        before["event"] == "before" and before["binary"] == load(HERE.parent, "T.json")["binary_sha256"],
        "wrong T",
    )
    initial = before["initial"]
    check(before, initial, observe.settle.AC)
    low = initial["free_percent"]
    last = before["offset"]

    def take(event):
        nonlocal initial, low, last
        r = next(stream, None)
        require(r and r["event"] == event and r["offset"] > last, "incomplete trace replay")
        last = r["offset"]
        low = min(low, r["memory"]["free_percent"])
        if event == "ready":
            require(r["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
            initial = r["memory"]
        check(r, initial, observe.settle.AC)
        return r

    while last - before["offset"] < 30_000_000_000:
        take("hold")
    take("load")
    ready = take("ready")
    require(ready["loaded"] == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "bad snapshot")
    while last - ready["offset"] < 10_000_000_000:
        take("hold")
    for group, arm in observe.sequence():
        sample = take("sample")
        require((sample["batch"], sample["arm"]) == (group, arm), "arm order drift")
        observe.notify.validate("T", arm, "I", sample["sample"])
    end = take("after")
    require(end["parent"] == END["endpoint"] and next(stream, None) is None, "parent or trailing rows")
    return dict(
        binary=before["binary"],
        trace_sha256=end["trace_sha256"],
        minimum_free=low,
        power=before["power"],
        initial_swapouts=before["initial"]["swapouts"],
        final_swapouts=initial["swapouts"],
    )


def validate_groups(row):
    require(len(row["groups"]) <= 196, "unresolved group boundary")
    complete = []
    for group in row["groups"]:
        require(0 < len(group) <= 4, "overlapping wakeups")
        previous = 0
        require(sum(j[5] for j in group) <= 1, "more than one next receiver")
        for worker, ready, start, same, active, resumed in group:
            require(resumed in (0, 1) and -1 <= active <= start - ready, "bad P observation")
            require(0 <= worker < 4 and previous <= ready <= start and same in (0, 1), "bad transition")
            previous = ready
        require(group[0][1] == 0, "unanchored time")
        if len(group) != 4 or len({job[0] for job in group}) != 4:
            continue
        if row["arm"] in "DP":
            require([job[0] for job in group] == list(range(4)), "private receiver order")
        complete.append(group)
    return complete


def summary(groups):
    lag = [[j[2] - j[1] for j in g] for g in groups]
    starts = [[j[2] for j in g] for g in groups]
    if not groups:
        return dict(calls=0)
    last = [v.index(max(v)) for v in lag]
    ordered = [sorted(range(4), key=v.__getitem__) for v in starts if len(set(v)) == 4]
    return dict(
        calls=len(groups),
        delay=[distribution(col) for col in zip(*lag)],
        longest=[last.count(i) for i in range(4)],
        ties=sum(v.count(max(v)) > 1 for v in lag),
        longest13=sum(i in (0, 2) for i in last),
        start_ties=len(groups) - len(ordered),
        first42=sum(order[:2] == [3, 1] for order in ordered),
        same_p=[sum(j[3] for j in col) for col in zip(*groups)],
        next_on_join_p=[sum(j[5] for j in col) for col in zip(*groups)],
        p_activated=[sum(j[4] >= 0 for j in col) for col in zip(*groups)],
        until_activation=[
            distribution(j[4] for j in col if j[4] >= 0) if any(j[4] >= 0 for j in col) else None
            for col in zip(*groups)
        ],
    )


def score(folder=HERE):
    with (folder / "trace-run.jsonl").open() as f:
        env = read(map(json.loads, f))
    with (folder / "settle.jsonl").open() as f:
        require(observe.settle.ready(list(map(json.loads, f))[-13:]), "missing settle")
    with gzip.open(folder / "wakeups.jsonl.gz", "rb") as f:
        rows = list(map(json.loads, f))
    require([(r["batch"], r["arm"]) for r in rows] == list(observe.sequence()), "missing replays")
    both = {arm: [] for arm in observe.notify.ARMS}
    coverage = []
    for row in rows:
        valid = validate_groups(row)
        coverage.append(
            dict(
                arm=row["arm"],
                batch=row["batch"],
                expected=196,
                observed=len(row["groups"]),
                complete=len(valid),
                events=sum(map(len, row["groups"])),
            )
        )
        if row["batch"]:
            both[row["arm"]].extend(valid)
    return dict(
        environment=env,
        coverage=coverage,
        by_arm={a: summary(g) for a, g in both.items()},
        inputs={f: probe.sha(folder / f) for f in ("settle.jsonl", "trace-run.jsonl", "wakeups.jsonl.gz")},
        sources={
            f: probe.sha(HERE / f) for f in ("protocol.md", "observe.py", "extract.py", "score_trace.py")
        },
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
