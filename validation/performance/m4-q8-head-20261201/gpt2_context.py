#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Rebuild the frozen probes with GPT-2's 1,024-position capacity and its ungated FFN."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from build import HERE, probe


def prepare(original, out, go):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    fixture = str(probe.PACKAGE / "resident_test.go")
    observer = str(probe.PACKAGE / "attention_probe_test.go")
    gated = b"{b.Gate, b.Up, b.Down} {\n\t\t\tif p.q4Native {"
    old = b'loadHFModelFormat(ctx, dir, 2048, 8192, "q4-mixed")'
    new = old.replace(b"2048", b"1024")
    env = probe.isolated_go_environment()
    patch = dict(
        context=1024, fixture=fixture, observer=observer, script_sha256=probe.sha(Path(__file__)), builds={}
    )
    for arm, expected in manifest["builds"].items():
        base, dest = original / arm, out / arm
        if (
            json.loads((base / "build.json").read_bytes()) != expected
            or probe.command(go, "version", env=env) != expected["go"]
        ):
            raise ValueError("unexpected original build or toolchain")
        (dest / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
        sources = {}
        for name, digest in expected["sources"].items():
            source = base / name
            if probe.sha(source) != digest:
                raise ValueError(f"source differs in {arm}: {name}")
            data = source.read_bytes()
            if name == fixture:
                if data.count(old) != 1:
                    raise ValueError("unexpected resident load call")
                data = data.replace(old, new)
            elif name == observer:
                if data.count(gated) != 1:
                    raise ValueError("unexpected FFN routing observer")
                data = data.replace(gated, gated.replace(b"if p.q4Native", b"if p != nil && p.q4Native"))
            (dest / name).write_bytes(data)
            sources[name] = hashlib.sha256(data).hexdigest()
        binary = dest / "resident.test"
        subprocess.run(
            [go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
            cwd=dest,
            env=env,
            check=True,
        )
        identity = dict(expected, sources=sources, sha256=probe.sha(binary))
        (dest / "build.json").write_text(json.dumps(identity, indent=2) + "\n")
        patch["builds"][arm] = dict(
            fixture_sha256=sources[fixture],
            observer_sha256=sources[observer],
            binary_sha256=identity["sha256"],
        )
    (out / "gpt2-fixture.json").write_text(json.dumps(patch, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "output"):
        parser.add_argument(name, type=lambda s: Path(s).resolve())
    parser.add_argument("--go", default="go")
    args = parser.parse_args()
    prepare(args.original, args.output, args.go)
