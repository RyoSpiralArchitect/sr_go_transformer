# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the baseline profile, adoption gates and production source identity."""
import argparse
import importlib.util
import json
from pathlib import Path
from profile_driver import BASE, phase, score

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("value_release", HERE.parent / "m4-seven-kv-values-20261208/release.py")
value_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(value_release)
value_release.HERE = HERE


def decision():
    folder = HERE / "profile"
    build = json.loads((folder / "build.json").read_bytes())
    meta = json.loads((folder / "run.json").read_bytes())
    _, _, _, _, _, _, canonical = next(phase.fixed.cells())
    if not (build["revision"] == BASE and build["driver"] == phase.probe.sha(HERE / "profile_driver.py")
            and meta["exact_parent"] and meta["canonical_digest"] == canonical):
        raise ValueError("baseline profile identity differs")
    if score(folder) != value_release.read("profile/result.json"):
        raise ValueError("baseline profile replay differs")
    return value_release.decide()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    ref = parser.parse_args().revision
    selected = decision()
    if selected != value_release.read("decision.json"):
        raise ValueError("archived decision differs")
    arm = selected["selected"]
    print(value_release.verify(ref, value_release.read(f"fixed/{arm}.json")), "matches", arm)
