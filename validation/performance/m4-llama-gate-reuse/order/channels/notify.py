# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Counterbalanced channel delivery controls for one fixed Llama parent."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from order import panel
from order.caller import paired
from order.panel import require

ARMS = "QSDP"


def schedule(tag):
    require(tag in paired.RUNS, "unknown panel")
    batch = int(tag[1])
    for arm in ARMS if batch == 1 else ARMS[::-1]:
        yield "warm", 0, arm, "I"
    for kind, group, label in panel.schedule(batch, "N"):
        if kind == "warm":
            continue
        key = "I"
        if tag[0] == "G" and kind == "mixed":
            key = group - 1 if batch == 1 else 24 - group
        yield kind, group, ARMS["IRCV".index(label)], key


def rotation(key):
    return key % 4 if isinstance(key, int) else 0


def request(arm, key):
    return dict(arm=arm, rotation=rotation(key), orders=panel.plan(key))


def validate(mode, arm, key, s):
    require(mode in ("G", "T") and arm in tuple(ARMS), "unknown route")
    require(s["Arm"] == arm and s["Rotation"] == rotation(key), "executor mismatch")
    require(s["signature"] == panel.SIG, "signature mismatch")
    require(len(s["ns"]) == 7 and all(type(n) is int and n > 0 for n in s["ns"]), "step timing")
    require(
        all(type(s[f]) is int and s[f] >= 0 for f in ("workspace_bytes", "allocations", "bytes")),
        "allocations",
    )
    require(("Trace" in s) == (mode == "G"), "unexpected clocks")
    if mode == "T":
        require(key == "I", "ordinary order")
        return
    require(len(s["Trace"]) == 7, "wrong step count")
    for n, trace, orders in zip(s["ns"], s["Trace"], panel.plan(key)):
        joined = trace["Joined"]
        require(
            len(trace["Jobs"]) == len(joined) == 28
            and all(type(t) is int and t > 0 for t in joined)
            and sum(joined) <= n,
            "dispatch total",
        )
        for jobs, span, order in zip(trace["Jobs"], joined, orders):
            require(len(jobs) == 4, "job count")
            previous = 0
            for slot, job in enumerate(jobs):
                require(len(job) == 8 and all(type(v) is int for v in job), "noninteger job")
                region, wid, private, tiles, before, after, start, finish = job
                require(region == order[slot] and tiles == 64, "work changed")
                require(0 <= wid < 4 and private == int(arm in "DP"), "wrong receive")
                if private:
                    require(wid == (slot + rotation(key)) % 4, "wrong owner")
                # A receiver may start (or even finish) before the send returns.
                require(
                    previous <= before <= after <= span and before <= start < finish <= span,
                    "invalid send timeline",
                )
                previous = after


if __name__ == "__main__":
    paired.run(
        Path(sys.argv[1]).resolve(),
        Path(sys.argv[2]).resolve(),
        home=HERE,
        sequence=schedule,
        verify=validate,
        fields=request,
    )
