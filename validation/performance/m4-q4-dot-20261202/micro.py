#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Rebuild and compare the three Q4 projection screens on an Apple M4."""

import argparse
import gzip
import json
from pathlib import Path
import subprocess

from study import HERE, SPEC, probe

MODES = ("native-vs-go", "half-lookup", "wide-load")
ORDERS = ("AB", "BA", "BA", "AB", "AB", "BA")


def build(version, dest, go, env):
    files = {
        k: v for k, v in probe.sources({"runtime": SPEC["base"]}).items() if not k.endswith("_test.go")
    }
    files[str(probe.PACKAGE / "dot_test.go")] = (HERE / "dot_test.go.txt").read_bytes()
    (dest / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (dest / name).write_bytes(data)
    if version != "reference":
        patch = gzip.decompress((HERE / (version + ".patch.gz")).read_bytes())
        subprocess.run(["patch", "-s", "-p1"], input=patch, cwd=dest, check=True)
        name = str(probe.PACKAGE / "q4_ffn_darwin_arm64.s")
        files[name] = (dest / name).read_bytes()
    binary = dest / "micro.test"
    subprocess.run(
        [go, "test", "-trimpath", "-buildvcs=false", "-c", "-o", binary, "./cmd/monolith"],
        cwd=dest,
        env=env,
        check=True,
    )
    manifest = json.loads((HERE / "micro-builds.json").read_bytes())
    if dict(sources=probe.digests(files), sha256=probe.sha(binary)) != manifest[version]:
        raise ValueError("projection fixture or executable differs")
    return binary


def run(mode, dest, go):
    env = probe.isolated_go_environment()
    if (
        probe.command(go, "version", env=env) != SPEC["go"]
        or probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != SPEC["cpu"]
    ):
        raise ValueError("requires the recorded M4 and Go toolchain")
    control = build("reference", dest / "A", go, env)
    other = control if mode == "native-vs-go" else build(mode, dest / "B", go, env)
    with (dest / (mode + ".jsonl")).open("x", buffering=1) as out:
        for rnd, order in enumerate(ORDERS):
            for arm in order:
                binary = control if arm == "A" else other
                switch = "0" if mode == "native-vs-go" and arm == "A" else "all+attention"
                cmd = [
                    binary,
                    "-test.run=^$",
                    "-test.bench=^BenchmarkM4Q4Dot$",
                    "-test.benchtime=12x",
                    "-test.benchmem",
                ]
                raw = subprocess.check_output(cmd, text=True, env=dict(env, MONOLITH_Q4_FFN_NEON=switch))
                print(json.dumps(dict(round=rnd, arm=arm, binary=probe.sha(binary), raw=raw)), file=out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=MODES)
    cli.add_argument("output", type=Path)
    cli.add_argument("--go", default="go")
    args = cli.parse_args()
    run(args.mode, args.output.resolve(), args.go)
