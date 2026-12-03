#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay all three phases and verify the runtime on first publication."""
import argparse
import json
from pathlib import Path

import http_collect
import tile_score
from verify_release import verify

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def decision(study):
    tile = study / "tile"
    diagnosis = tile_score.score("diagnosis", tile, tile)
    pairs = tile_score.score("pairs", tile, tile, previous=diagnosis)
    http = http_collect.score(study)
    for path, actual in ((tile / "diagnosis-result.json", diagnosis),
                         (tile / "pairs-result.json", pairs),
                         (study / "http-result.json", http)):
        if read(path) != actual:
            raise ValueError(f"published results differ from replay: {path.name}")
    with (study / "http.jsonl").open() as journal:
        start = json.loads(next(journal))
    if start["time_ns"] <= pairs["end_ns"]:
        raise ValueError("HTTP must start after the ordinary tile comparison")
    passed = diagnosis["passed"] and pairs["passed"] and http["passed"]
    return {"diagnosis_passed": diagnosis["passed"], "tile_and_decode_passed": pairs["passed"],
            "http_passed": http["passed"], "shipped_http_arm": "B" if passed else "A"}


def check(ref):
    result = decision(HERE)
    if result != read(HERE / "decision.json"):
        raise ValueError("published decision differs from replay")
    arm = result["shipped_http_arm"]
    manifest = read(HERE / "http-freeze.json")["arms"][arm]
    return f"{verify(ref, manifest)} matches HTTP arm {arm} ({manifest['revision']})"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref", help="PR integration or pushed revision containing the first publication")
    print(check(parser.parse_args().ref))
