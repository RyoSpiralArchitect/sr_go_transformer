# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""Describe sensitivity of paired times without changing any selection rule."""

from fractions import Fraction
from itertools import groupby
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import clients, one
from order.panel import load, require


def describe(pairs):
    """Keep the original units and show the effect of every single omission."""
    # Both direct scorers take the median before rounding to binary64.
    return dict(
        **clients.influence(pairs, ratio=Fraction),
        wins=sum(n < z for z, n in pairs),
        saved_ns=sum(max(0, z - n) for z, n in pairs),
        lost_ns=sum(max(0, n - z) for z, n in pairs),
        median_delta_ns=median(n - z for z, n in pairs),
    )


def analyze(rows, baseline):
    observations = []
    for (_, idx), sequence in groupby(rows, lambda r: (r["batch"], r["pair"])):
        x, y = sequence
        if not idx or x["arm"] == y["arm"]:
            continue
        by = {r["arm"]: r["sample"]["ns"] for r in (x, y)}
        require(set(by) == {"Z", "N"} and all(len(d) == 7 for d in by.values()), "not a paired replay")
        observations.append((by["Z"], by["N"]))
    whole = describe([(sum(z), sum(n)) for z, n in observations])
    original = baseline["ratios"]["total"]
    arms = baseline["arms"]
    require(
        whole["pairs"] * 7 == arms["Z"]["steps"] == arms["N"]["steps"]
        and whole["all"]["median"] == original["ratio"]
        and whole["wins"] == original["wins"]
        and whole["all"]["total"] == arms["N"]["wall_ns"] / arms["Z"]["wall_ns"]
        and whole["saved_ns"] - whole["lost_ns"] == arms["Z"]["wall_ns"] - arms["N"]["wall_ns"],
        "mixed pairs drift",
    )
    position = [describe([(z[i], n[i]) for z, n in observations]) for i in range(7)]
    remaining = describe([(sum(z[1:]), sum(n[1:])) for z, n in observations])
    return dict(whole=whole, by_position=position, following_six=remaining)


def score(root=HERE / "one"):
    fixed = one.score(root)
    require(fixed == load(root, "result.json"), "receipt drift")
    results = {}
    for order, data in fixed["runs"].items():
        rows, _ = one.ordinary(root / order, order)
        results[order] = {k: analyze(subset, data["cells"][k]) for k, subset in rows.items()}
    return results


if __name__ == "__main__":
    require(len(sys.argv) <= 2, "expected at most one result directory")
    root = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else HERE / "one"
    print(json.dumps(score(root), indent=2))
