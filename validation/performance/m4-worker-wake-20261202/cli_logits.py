#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check the ordinary candidate CLI against the preceding release's full logits."""

from array import array
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from trial import PREVIOUS, SPEC, golden, probe, stage
from verify_cli import build_cli


def check(dirs, out, go):
    env = dict(probe.isolated_go_environment(), GOOS="darwin", GOARCH="arm64", GOARM64="v8.0")
    if (
        probe.command(go, "version", env=env) != SPEC["go"]
        or probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != SPEC["cpu"]
        or sys.byteorder != "little"
        or array("f").itemsize != 4
        or probe.SWITCH in env
    ):
        raise ValueError("unexpected native CLI environment")
    previous = json.loads((PREVIOUS / "cli.json").read_bytes())
    out.mkdir(parents=True, exist_ok=False)
    binaries = {
        arm: build_cli(SPEC[ref], out / arm, go, env) for arm, ref in (("A", "base"), ("B", "candidate"))
    }
    if probe.sha(binaries["A"]) != previous["builds"]["B"]["sha256"]:
        raise ValueError("ordinary baseline binary differs from preceding release")
    result = dict(binaries={a: probe.sha(b) for a, b in binaries.items()}, cases=[])
    for model, snapshot in dirs.items():
        start, _, _ = golden(model)
        with TemporaryDirectory(dir=out) as directory:
            stage(snapshot, Path(directory), start["files"])
            for c in (c for c in previous["cases"] if c["model"] == model):
                expected = c["outputs"]["A/unset"]
                output = json.loads(
                    subprocess.check_output(
                        [binaries["B"], "infer-hf", "-hf-model", directory, *c["flags"]],
                        env=env,
                        timeout=360,
                    )
                )
                rows = output["logits"]
                if (
                    len(rows) != 4
                    or any(len(row) != c["vocab"] for row in rows)
                    or any(not math.isfinite(v) for row in rows for v in row)
                ):
                    raise ValueError("incomplete or nonfinite output")
                observed = dict(
                    ids=output["token_ids"],
                    logits_sha256_le_f32=[hashlib.sha256(array("f", row)).hexdigest() for row in rows],
                )
                result["cases"].append(
                    dict(model=model, revision=start["revision"], flags=c["flags"], observed=observed)
                )
                (out / "cli.json").write_text(json.dumps(result, indent=2) + "\n")
                if observed != expected:
                    raise ValueError(f"{model} ID or full-vector hash differs")
                print(model, observed["ids"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("llama", "qwen", "gpt", "out"):
        cli.add_argument(name, type=lambda p: Path(p).resolve())
    cli.add_argument("--go", default="go")
    args = cli.parse_args()
    check(dict(zip(("llama32-3b", "qwen25", "gpt2"), (args.llama, args.qwen, args.gpt))), args.out, args.go)
