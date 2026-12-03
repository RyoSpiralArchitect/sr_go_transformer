#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify collector dependencies and reconstruct the exact sources of every measured binary."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

import tile_score as replay

tile = replay.tile
COLLECTOR_REV = "32acd0aa8bac589fd5cfe72c5237d87a685f7729"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=tile.ROOT)


def verify(builds, repaired=False):
    replay.identities(builds, "pairs", replay.CANDIDATE, repaired)
    # These transitive imports are committed at the collector freeze; the
    # original journal header also hashes the model inputs and direct helpers.
    deps = set(tile.inputs()) | {
        "scripts/compare_inference.py", "scripts/quant_quality.py",
        "validation/performance/m4-q8-head-20261201/build.py",
        "validation/performance/q8-compact-head-20261118/variants.py",
        "validation/performance/m4-qwen-kv7-20261204/protocol.json",
    }
    for path in sorted(deps):
        tile.require((tile.ROOT / path).read_bytes() == git("show", COLLECTOR_REV + ":" + path),
                     "collector input changed since freeze: " + path)
    if repaired:
        overlay = Path(replay.tile_v2.__file__).resolve()
        frozen = "29781f5a5b739b2cf8cf9c4c2ad7208ce5af42c4"
        tile.require(overlay.read_bytes() == git("show", frozen + ":" + str(overlay.relative_to(tile.ROOT))),
                     "ordinary repair changed since freeze")
    result = {}
    for arm in "AB":
        record = json.loads((builds / (arm + ".json")).read_bytes())
        rev = record["revision"]
        names = git("ls-tree", "--full-tree", "-r", "-z", "--name-only", rev, "--",
                    "cmd/monolith", "go.mod", "go.sum").split(b"\0")
        raw = {name.decode(): git("show", rev + ":" + name.decode()) for name in names if name}
        hashes = {path: sha256(data).hexdigest() for path, data in raw.items()
                  if path in ("go.mod", "go.sum") or (path.endswith((".s", ".go")) and not path.endswith("_test.go"))}
        tile.require(hashes == record["sources"], "production sources differ from build " + arm)
        for mode, expected in record["compiled"].items():
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp)
                for path, data in raw.items():
                    dest = src / path
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    dest.write_bytes(data)
                (replay.tile_v2.fixture if repaired else tile.fixture)(src / "cmd/monolith", mode)
                digests = json.dumps(tile.prior.all_digests(src), sort_keys=True)
                tile.require(sha256(digests.encode()).hexdigest() == expected, "fixture sources differ: " + arm + "/" + mode)
        result[arm] = record["compiled"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("builds", type=Path)
    builds = parser.parse_args().builds
    print(json.dumps({"first": verify(builds), "repaired": verify(builds / "ordinary", True)}, indent=2))
