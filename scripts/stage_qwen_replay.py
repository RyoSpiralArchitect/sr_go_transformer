#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage historical Qwen journal checks without replacing a working-tree file."""

import argparse
from hashlib import sha256
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
FROZEN = "validation/performance/m4-qwen-kv7-20261204/measured/compare_inference.py.txt"
EXPECTED = "1191d585ccc1dbbd3394ab9d78172a9ea9b802b6d8b5b7b6a933dc08cd7a1a94"


def stage(root, target):
    target = target.resolve()
    if any(target.is_relative_to((root / src).resolve()) for src in ("validation", "scripts", "testdata")):
        raise ValueError("use a new folder outside validation, scripts and testdata")
    frozen = (root / FROZEN).read_bytes()
    if sha256(frozen).hexdigest() != EXPECTED:
        raise ValueError("changed historical comparison tool")
    target.mkdir()
    scripts = target / "scripts"
    shutil.copytree(root / "scripts", scripts,
                    ignore=shutil.ignore_patterns("compare_inference.py", "__pycache__", "*.pyc"))
    (scripts / "compare_inference.py").write_bytes(frozen)
    shutil.copytree(root / "testdata/probes", target / "testdata/probes")
    # Keep every collector, manifest, and negative control byte-for-byte.
    # No git history, model weights, user caches or executable builds needed.
    shutil.copytree(root / "validation", target / "validation",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    stage(ROOT, parser.parse_args().target)
