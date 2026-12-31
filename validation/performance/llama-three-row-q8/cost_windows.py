# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Descriptive context only. The older cap screen never enters the Q8 decision."""
from statistics import median


def prior_windows():
    import screen
    original, record = screen.load()
    screen.verify(original, record)
    records = original["actor"]["rows"][1:]
    result = {}
    for group, end, calls in (("eight", 4, 3), ("bos", 7, 7)):
        by_round = []
        for i in range(8):
            pair = {r["Case"]["Arm"]: r["Times"][0] for r in records
                    if r["Case"]["Group"] == group and r["Case"]["Round"] == i}
            d, p = pair["D"], pair["P"]
            changes = [((p[j+1]-p[j])-(d[j+1]-d[j])) / 1e6 for j in range(7)]
            delta = ((p[end]-p[0])-(d[end]-d[0])) / 1e6
            by_round.append(dict(delta=delta, per_call=delta/calls, gap_deltas=changes))
        result[group] = dict(rows=by_round, opportunities=calls,
                             delta=median(r["delta"] for r in by_round),
                             per_call=median(r["per_call"] for r in by_round),
                             gaps=[median(r["gap_deltas"][j] for r in by_round) for j in range(7)])
    return result
