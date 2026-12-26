# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from order.caller import paired
from hybrid.hybrid_panel import SETS

SHIFTS = dict(B=0, S=1, R=-1)


def schedule(tag):
    name = "forward" if tag[1] == "1" else "reverse"
    for i, group in enumerate(SETS[name]):
        kind = "warm" if i == 0 else "mixed" if len(group) == 3 else "control"
        for arm in group.translate(str.maketrans("BCH", "BRS")):
            yield kind, i, arm, "I"


def request(arm, key):
    return dict(orders=paired.plan(key), shift=SHIFTS[arm])


def validate(mode, arm, key, sample):
    paired.validate(mode, arm, key, sample)
    paired.require(("Assigned" in sample) == (mode == "G"), "wrong probe")
    if mode == "G":
        value = SHIFTS[arm]
        counts = [64 - value, 64 + value] * 2
        paired.require(sample["Assigned"] == [[counts] * 28] * 7, "wrong tile assignment")


if __name__ == "__main__":
    paired.run(
        Path(sys.argv[1]).resolve(),
        Path(sys.argv[2]).resolve(),
        home=HERE,
        sequence=schedule,
        verify=validate,
        fields=request,
    )
