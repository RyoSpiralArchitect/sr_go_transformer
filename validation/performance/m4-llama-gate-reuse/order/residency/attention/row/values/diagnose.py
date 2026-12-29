# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Isolate the incremental effect of native pages with the existing clocks."""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
if __package__:
    from . import make
else:
    import make
from order.residency.attention.row.waits import occupancy, one, paired_trace, stage
from order.panel import load, probe, require


class Pages:
    DIAGNOSTIC_ARMS = "NA"

    @staticmethod
    def plan():
        return probe.sha(HERE / "profile.md")

    @staticmethod
    def manifest(folder, key):
        require(key in ("shared", "clocks"), "diagnostic mode")
        record = load(folder, key + ".json")
        original = make.manifest(HERE / "forward")
        if key == "shared":
            require(record == original, "trace binary drift")
        else:
            require(
                all(record[k] == original[k] for k in ("revision", "go", "fixture_sha256", "sources")),
                "source drift",
            )
            stamps = record["diagnostic"]
            require(
                stamps["stamped"]
                and stamps["compiled"] != original["diagnostic"]["compiled"]
                and stamps["protocol"] == Pages.plan()
                and stamps
                == dict(
                    original["diagnostic"], stamped=True, compiled=stamps["compiled"], protocol=Pages.plan()
                ),
                "incorrect job clocks",
            )
            test = "fixed_resident_test.go"
            driver = record["fixture_files"][test]
            require(
                driver != original["fixture_files"][test]
                and record["fixture_files"] == {**original["fixture_files"], test: driver},
                "different driver",
            )
        return record


def instrument(src):
    info = make.instrument(src, stamped=True)
    return dict(info, protocol=Pages.plan())


def score(folder, name):
    return one.diagnostics(folder, name, study=Pages)


def quarters(root):
    """Partition each forward independently in the trace and the job clocks."""
    data = {}
    for mode in ("trace", "clocks"):
        rows, _ = one.read(root / mode, mode, study=Pages)
        data[mode] = {}
        for cell in paired_trace.CELLS:
            group = [r for r in rows if r["cell"] == cell and r["pair"]]
            blocks = occupancy.describe(group) if mode == "trace" else occupancy.job_quarters(group, 7)
            require(set(blocks) == set(Pages.DIAGNOSTIC_ARMS), "missing diagnostic arm")
            data[mode][cell] = blocks
    return data


if __name__ == "__main__":
    action = sys.argv[1]
    root = Path(sys.argv[2]).resolve()
    if action == "build":
        require(not any((root / k).exists() for k in ("clocks", "clocks.json")), "existing clocks")
        stage.build(stage.pair.b.trial.REV, root, "clocks", instrument=instrument)
        Pages.manifest(root, "clocks")
    elif action == "quarters":
        print(json.dumps(quarters(root), indent=2))
    else:
        mode = sys.argv[3]
        require(mode in ("trace", "clocks"), "diagnostic name")
        if action == "run":
            one.run(root, Path(sys.argv[4]).resolve(), mode, study=Pages)
            if mode == "trace":
                paired_trace.extract(root, study=Pages)
        elif action == "save":
            one.save(root, HERE / mode, mode, study=Pages)
        else:
            require(action == "score", "unknown operation")
        print(json.dumps(score(root, mode), indent=2))
