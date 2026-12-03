#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reconstruct ordinary build inputs from the measured commits in a full checkout."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

import collect

HERE = Path(__file__).resolve().parent


def git(*args):
    return subprocess.check_output(["git",*args],cwd=collect.ROOT)


def verify(archive):
    result={}
    for arm,rev in (("A",collect.BASE),("C",collect.CANDIDATE)):
        record=json.loads((archive/(arm+".json")).read_bytes())
        if record["revision"]!=rev:
            raise ValueError("wrong measured revision")
        paths=git("ls-tree","-r","--name-only","-z",rev,"--","cmd/monolith","go.mod","go.sum").split(b"\0")
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)
            for name in filter(None,paths):
                path=src/name.decode()
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(git("show",rev+":"+name.decode()))
            sources={n:h for n,h in collect.prior.all_digests(src).items() if n in ("go.mod","go.sum") or
                     n.endswith((".go",".s")) and not n.endswith("_test.go")}
            collect.fixture(src/"cmd/monolith",arm)
            compiled=sha256(json.dumps(collect.prior.all_digests(src),sort_keys=True).encode()).hexdigest()
            if sources!=record["sources"] or compiled!=record["compiled_sha256"]:
                raise ValueError("ordinary source/fixture digest mismatch for "+arm)
            result[arm]=compiled
    return result


if __name__=="__main__":
    print(json.dumps(verify(HERE),indent=2))
