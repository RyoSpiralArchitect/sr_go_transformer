# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A separate same-binary, same-setting disjoint prompt diagnostic."""

from collections import defaultdict
import json
import statistics
import sys

import stage_suffix as stage
from stagger import require
from verify_http import summarize
import audit as prefill
import verify_actor as va


def schedule():
    # Keep one executable and the very same switch value on every call.
    # X and Y are only receipt labels, assigned before observing times.
    different = [x for x in stage.scenarios("actor") if x["Group"] == "different"]
    warm = [dict(row, Group="warm", Arm="P") for row in different[:2]]
    return warm + [dict(row, Arm="P", Group={"P": "X", "T": "Y"}[row["Arm"]],
                       Round=4 * block + row["Round"])
                   for block in range(3) for row in different]


def verify(run, seen):
    prefill.guard(run, "m4")
    inputs = prefill.read(prefill.HERE / "inputs.json")
    setup, *rows = run["rows"]
    require(setup["version"] == "go1.27.1" and setup["prompt"] == inputs["A1024"]["ids"]
            and setup["load"] > 0 and len(rows) == 26, "control inventory")
    pairs, order = defaultdict(dict), defaultdict(list)
    for row, case in zip(rows, schedule(), strict=True):
        require(row["Case"] == case and "Probe" not in row, "control plan")
        va.check_ticks(row, 64, False, False)
        for i, letter in enumerate(case["Order"]):
            result = row["IDs"][i], row["Text"][i], row["Reason"][i], len(row["Times"][i])
            require(row["Prompt"][i] == inputs[letter + "64"]["ids"]
                    and result == seen[letter, 64, 8], "control output")
        values = va.timing(row["Times"])
        if case["Group"] == "warm":
            continue
        key = case["Round"] // 4, "different", case["Round"], case["Order"]
        arm = {"X": "D", "Y": "P"}[case["Group"]]
        pairs[key][arm] = values
        order[key].append(values["lead_gap"])
    blocks = [summarize({k: r for k, r in pairs.items() if k[0] == b})["different"]
              for b in range(3)]
    return dict(pooled=summarize(pairs)["different"],
                four_pair_ratios=[x["lead_gap"]["ratio"] for x in blocks],
                second_over_first=statistics.median(b / a for a, b in order.values()),
                outside_10pct=sum(not .9 <= b / a <= 1.1 for a, b in order.values()))


if __name__ == "__main__":
    json.dump(schedule(), sys.stdout, indent=2)
    print()
