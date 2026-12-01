#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build a resident probe from all production sources at an immutable revision."""
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "q4-attention-neon-20261124"))
import probe

PROFILE = HERE.parent / "q4-intel-avx2-20261125" / "profile_test.go.txt"


def build(revision, dest, go):
    files = probe.sources({"runtime": revision})
    resident = str(probe.PACKAGE / "resident_test.go")
    # Include GPT-2 (50,257 words) in the existing large-head fixture.
    floor = b"head.Rows < 64<<10"
    if files[resident].count(floor) != 1:
        raise ValueError("unexpected resident vocabulary gate")
    files[resident] = files[resident].replace(floor, b"head.Rows < 32<<10").replace(b"65,536 outputs", b"32,768 outputs")
    ready = b'"routing": attentionProbeRoutes(m)'
    if files[resident].count(ready) != 1:
        raise ValueError("unexpected model handshake")
    available = b"q8NativeHead != nil" if b"var q8NativeHead " in files[str(probe.PACKAGE / "monolith.go")] else b"false"
    fields = b', "q8_output": head.Q8 != nil, "head_shape": []int{head.Rows,head.Cols}, "native_q8": ' + available
    files[resident] = files[resident].replace(ready, ready+fields)
    marker = b'case "quit":'
    if files[resident].count(marker) != 1:
        raise ValueError("unexpected resident protocol")
    files[resident] = files[resident].replace(marker, b'case "profile":\n reply(profileDecode(t, ctx, c, req.Sessions, 4))\n' + marker)
    files[str(probe.PACKAGE / "profile_test.go")] = PROFILE.read_bytes()
    (dest / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (dest/name).write_bytes(data)
    env = probe.isolated_go_environment()
    binary = dest/"resident.test"
    subprocess.run([go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"], cwd=dest, env=env, check=True)
    identity = dict(runtime=revision, go=probe.command(go, "version", env=env), sources=probe.digests(files), sha256=probe.sha(binary))
    (dest/"build.json").write_text(json.dumps(identity, indent=2)+"\n")
    return binary, identity
