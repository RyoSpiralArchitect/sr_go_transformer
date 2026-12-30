# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Build private-heap residents from the exact selected and reference sources."""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import stage
from order.panel import load, probe, require


def plan(arm="S"):
    require(arm in ("Z", "S", "N"), "unknown heap policy")
    return probe.sha(HERE / ("compact.md" if arm == "N" else "private.md"))


def instrument(src, arm):
    diag = stage.stage(src, arm)
    path = src / "cmd/monolith/fixed_resident_test.go"
    old = probe.sha(path)
    path.write_text(stage.rep(path.read_text(), "\tdefer mapResident(t, m)()\n", ""))
    require("mapResident(t, m)" not in path.read_text(), "unexpected mapping")
    return dict(diag, storage="heap", private=plan(arm), original_fixture=old)


def manifests(folder, order):
    require(order in ("ZS", "SZ", "ZN", "NZ"), "private order")
    candidate = order.replace("Z", "")
    mapped = {"Z": stage.pair.manifests("Z")["Z"], "S": load(HERE / "confirm", "S.json")}
    builds = {}
    for arm in order:
        original = mapped["S" if arm == "N" else arm]
        runtime = original["diagnostic"]["runtime"]
        if arm == "N":
            compact = load(HERE, "verified-compact.json")
            require(compact["Z"]["runtime"] == mapped["Z"]["diagnostic"]["runtime"], "Z drift")
            require(compact["N"]["layout"] == compact["Z"]["layout"], "compact layout")
            runtime = compact["N"]["runtime"]
        current = load(folder, arm + ".json")
        d = current["diagnostic"]
        old = original["fixture_files"]
        new = current["fixture_files"]
        require(
            all(current[k] == original[k] for k in ("go", "revision", "sources", "fixture_sha256"))
            and d["runtime"] == runtime
            and d["cpu"] == original["diagnostic"]["cpu"]
            and d["policy"] == arm
            and d["protocol"] == stage.design(arm)
            and d["storage"] == "heap"
            and d["private"] == plan(arm)
            and new.keys() == old.keys()
            and d["original_fixture"] == old["fixed_resident_test.go"] != new["fixed_resident_test.go"]
            and all(new[k] == v for k, v in old.items() if k != "fixed_resident_test.go"),
            "private build mismatch",
        )
        builds[arm] = current
    require(builds["Z"]["fixture_files"] == builds[candidate]["fixture_files"], "different private fixtures")
    return builds


def score(root, candidate="S"):
    # Reuse the full independent scorer without pooling observations.
    from order.residency.attention.row.waits import direct

    require(candidate in ("S", "N"), "bad candidate")
    orders = ("Z" + candidate, candidate + "Z")
    runs = {order: direct.score(root / order, candidate, heap_order=order) for order in orders}
    builds = [manifests(root / order, order) for order in runs]
    require(builds[0] == builds[1], "recompiled during load reversal")
    return dict(runs=runs, passed=all(run["passed"] for run in runs.values()))


if __name__ == "__main__":
    folder = Path(sys.argv[2]).resolve()
    choice = sys.argv[3] if len(sys.argv) > 3 else "S"
    require(choice in ("S", "N"), "unknown private comparison")
    if sys.argv[1] == "build":
        for arm in "Z" + choice:
            require(
                not (folder / arm).exists() and not (folder / (arm + ".json")).exists(), "existing binary"
            )
            stage.build(stage.pair.b.trial.REV, folder, arm, instrument=lambda src: instrument(src, arm))
        manifests(folder, "Z" + choice)
    else:
        require(sys.argv[1] == "score", "bad action")
        print(json.dumps(score(folder, choice), indent=2))
