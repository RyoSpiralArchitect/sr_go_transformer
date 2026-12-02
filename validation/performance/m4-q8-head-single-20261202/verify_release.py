#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify a Git revision's production sources against the arm in this study's decision."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def verify(ref, manifest):
    revision = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    entries = git("ls-tree", "-r", "-z", revision, "--", "cmd/monolith", "go.mod", "go.sum")
    expected = {name: digest for name, digest in manifest["sources"].items() if not name.endswith("_test.go")}
    actual = {}
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        metadata, raw_name = entry.split(b"\t", 1)
        name = raw_name.decode()
        if name not in ("go.mod", "go.sum") and not (name.endswith((".go", ".s")) and not name.endswith("_test.go")):
            continue
        mode, kind, oid = metadata.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError(f"expected a regular source file at {name}")
        actual[name] = hashlib.sha256(git("cat-file", "blob", oid.decode())).hexdigest()
    different = sorted(name for name in actual.keys() | expected.keys() if actual.get(name) != expected.get(name))
    if different:
        raise ValueError("release source mismatch: " + ", ".join(different))
    return revision


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref", help="release commit, tag or branch to check against the archived decision")
    ref = parser.parse_args().ref
    shipped = json.loads((HERE / "decision.json").read_bytes())["shipped"]
    builds = json.loads((HERE / "builds.json").read_bytes())
    print(f"{verify(ref, builds[shipped])} matches arm {shipped}")
