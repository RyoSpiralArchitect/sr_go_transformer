# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Recreate one historical probe in a new folder. Never patch the checkout."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
RECORD = "287326b715eda11b2cf221555992cfbedf92aab747355cb46229492f10ac61e3"
BASE = "3252e0a662ceb61ed0c8ac544d61f4c4a7d543b8"
RUNTIME = "e0b473b206be6dbddb169224581a8d3711d02aea"
NAMES = ("boundary-D", "boundary-P", "bits", "actor", "split", "wide")
GROUPS = {"eight": "AH", "bos": "AC", "fifteen": "AJ", "single": "A"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def load():
    decision = HERE / "decision.json"
    require(not decision.exists() and not decision.is_symlink(),
            "held diagnostics cannot include a release decision")
    raw = (HERE / "candidate.json").read_bytes()
    require(sha256(raw).hexdigest() == RECORD, "changed study record")
    record = json.loads(raw)
    for name, digest in record["files"].items():
        require(checksum(HERE / name) == digest, "changed file " + name)
    require(set(record["builds"]) == set(NAMES), "probe inventory")
    for name, build in record["builds"].items():
        require(build["revision"] == (BASE if name == "boundary-D" else RUNTIME),
                "different base revision")
        require(checksum(HERE / (name + ".patch.gz")) == build["patch"], "changed patch")
    return record


def entry(arm, group, index, order):
    return dict(Group=group, Round=index, Arm=arm, Order=order, Length=64,
                Delay=int(len(order) > 1), Chunk=16, Limit=8)


def plan(name):
    if name == "bits":
        orders = ("AH", "HA", "AC", "CA", "AJ", "JA", "A")
        return [entry(a, "bits", i, order) for i, order in enumerate(orders) for a in "DP"]
    require(name == "actor", "unknown actor mode")
    items = [entry(a, "warm", -1, "AH") for a in "DP"]
    keys = list(GROUPS)
    for i in range(8):
        offset = i % 4
        for group in keys[offset:] + keys[:offset]:
            block = i + keys.index(group)
            pair = GROUPS[group]
            if block % 2:
                pair = pair[::-1]
            for arm in ("DP", "PD", "PD", "DP")[block % 4]:
                items.append(entry(arm, group, i, pair))
    return items


def inventory(root):
    package = root / "cmd/monolith"
    paths = [root / "go.mod", root / "go.sum", root / "validation/quality/corpus.json",
             *package.glob("*.go"), *package.glob("*.s")]
    files = {str(f.relative_to(root)): checksum(f) for f in paths}
    return sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def prepare(folder, name, build=False):
    record = load()["builds"][name]
    root = folder / "src"
    folder.mkdir()
    root.mkdir()
    archive = subprocess.check_output(
        ["git", "archive", record["revision"], "go.mod", "go.sum", "cmd/monolith",
         "validation/quality/corpus.json"], cwd=HERE.parents[2])
    subprocess.run(["tar", "xf", "-"], cwd=root, input=archive, check=True)
    require(inventory(root) == record["original"], "historical source mismatch")
    patch = gzip.decompress((HERE / (name + ".patch.gz")).read_bytes())
    # Keep whitespace from the generated assembly for byte-identical builds.
    subprocess.run(["git", "apply", "--no-index", "--whitespace=nowarn", "-"],
                   cwd=root, input=patch, check=True)
    require(inventory(root) == record["prepared"], "probe source mismatch")
    if name in ("bits", "actor"):
        path = folder / "plan.json"
        path.write_text(json.dumps(plan(name), indent=2) + "\n")
        require(checksum(path) == record["plan"], "changed probe plan")
    if build:
        subprocess.run(["go", "test", "-c", "-buildvcs=false", "-trimpath",
                        "-o", "../program.test", "./cmd/monolith"], cwd=root, check=True)
        require(checksum(folder / "program.test") == record["binary"], "probe binary mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=NAMES)
    parser.add_argument("output", type=Path)
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    prepare(args.output.resolve(), args.name, args.build)
