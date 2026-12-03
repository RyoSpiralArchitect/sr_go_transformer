#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reconstruct both instrumented source trees from a full Git checkout."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from short_build import HERE, PRIOR, ROOT, http, instrument


def verify(folder):
    diag = http.json.loads((folder / "diagnostic-builds.json").read_bytes())
    vanilla = http.json.loads((PRIOR / "http-freeze.json").read_bytes())["arms"]
    for arm in "AB":
        with TemporaryDirectory() as tmp:
            src = Path(tmp)
            rev = diag[arm]["source_revision"]
            http.require(rev == vanilla[arm]["revision"] == http.SPEC["revisions"][arm], "wrong revision")
            http.verify(rev, vanilla[arm])
            for key in vanilla[arm]["sources"]:
                path = src / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(subprocess.check_output(["git", "show", rev+":"+key], cwd=ROOT))
            instrument(src/"cmd/monolith/monolith.go")
            actual = {str(p.relative_to(src)):http.probe.sha(p) for p in src.rglob("*") if p.is_file()}
            http.require(actual == diag[arm]["compiled"], "diagnostic source reconstruction mismatch for "+arm)
    print("Both attributed source trees match the recorded builds.")


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    verify(p.parse_args().folder)
