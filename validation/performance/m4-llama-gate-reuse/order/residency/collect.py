# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the frozen quartet schedule with fixed-order rows and process CPU clocks."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from order.channels import notify, settle
from order.caller import paired
from order.panel import END, SIG, load, probe, require

ARMS = "AWCB"
PARTS = ("QKV", "Attention", "O", "Gate", "Down", "Head")
TRACE_ORDERS = ("ABCW", "AWCB", "BCWA")


def schedule(tag):
    for kind, i, arm, _ in notify.schedule(tag):
        yield kind, i, ARMS[notify.ARMS.index(arm)], "I"


def trace_sequence():
    for batch, order in enumerate(TRACE_ORDERS):
        for arm in order:
            yield batch, arm


def request(arm, key):
    require(key == "I" and arm in tuple(ARMS), "bad request")
    return dict(arm=arm)


def calls(arm):
    return dict(zip(PARTS, (28 if arm in "CB" else 84, 28, 28, 28, 28, 1)))


def validate(mode, arm, key, sample):
    request(arm, key)
    require(mode in ("G", "T") and sample["Arm"] == arm, "route mismatch")
    require(sample["signature"] == SIG, "output drift")
    require(len(sample["ns"]) == len(sample["CPU"]) == 7, "step count")
    for wall, clocks in zip(sample["ns"], sample["CPU"]):
        require(type(wall) is int and wall > 0, "wall time")
        require(
            len(clocks) == 2 and all(type(t) is int and t >= 0 for t in clocks) and clocks[0] > 0,
            "CPU time",
        )
    for k in ("workspace_bytes", "allocations", "bytes"):
        require(type(sample[k]) is int and sample[k] >= 0, "allocation accounting")
    require(("Trace" in sample) == (mode == "G"), "wrong diagnostic mode")
    if mode == "T":
        return
    require(len(sample["Trace"]) == 7, "diagnostic steps")
    for wall, step in zip(sample["ns"], sample["Trace"]):
        require(set(step) == set(PARTS), "missing phase")
        for part, count in calls(arm).items():
            rec = step[part]
            require(all(type(v) is int and v >= 0 for v in rec.values()), "invalid counters")
            require(rec["Calls"] == count and rec["Jobs"] == 4 * count, "work mismatch")
            require(rec["Hits"] <= rec["Jobs"] and rec["Attempts"] <= rec["Jobs"], "poll counts")
            require(0 < rec["LongestNS"] <= rec["JoinNS"], "callback timing")
            if arm in "AC":
                require(rec["Hits"] == rec["Attempts"] == 0, "blocking worker polled")
            if part in ("Gate", "Head"):
                require(rec["Attempts"] == 0, "unexpected polling after activation boundary or head")
        require(sum(p["JoinNS"] for p in step.values()) <= wall, "overlapping dispatches")
        hits = sum(p["Hits"] for p in step.values())
        attempts = sum(p["Attempts"] for p in step.values())
        require(hits <= attempts and (attempts > 0) == (arm in "WB"), "unmatched poll")


def stable(folder):
    window = [json.loads(row) for row in (folder / "settle.jsonl").read_text().splitlines()][-13:]
    require(len(window) == 13 and settle.ready(window), "60-second AC preflight")
    require(all(a["elapsed_ns"] < b["elapsed_ns"] for a, b in zip(window, window[1:])), "preflight order")


def collect(folder, model):
    stable(folder)
    require(load(HERE.parent, "result.json")["environment"]["power"] == settle.AC, "AC reference")
    require(probe.sha(folder / "snapshots/1-1024.bin") == END["file_sha256"], "snapshot changed")
    for mode in "GT":
        ref = load(HERE, mode + ".json")
        require(load(folder, mode + ".json") == ref and probe.sha(folder / mode) == ref["binary_sha256"], "build changed")
    paired.run(folder, model, home=HERE, sequence=schedule, verify=validate, fields=request)


if __name__ == "__main__":
    collect(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
