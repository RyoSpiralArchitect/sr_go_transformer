#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check greedy IDs and every float32 CLI logit across releases and startup modes."""

import argparse
from array import array
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from study import SPEC, golden, probe
from measure import stage
from verify_cli import build_cli


def run(snapshots, out, go):
    env = dict(probe.isolated_go_environment(), GOOS="darwin", GOARCH="arm64", GOARM64="v8.0")
    if (
        probe.command(go, "version", env=env) != SPEC["go"]
        or probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != SPEC["cpu"]
        or sys.byteorder != "little"
        or array("f").itemsize != 4
        or probe.SWITCH in env
    ):
        raise ValueError("unexpected native build or environment")
    out.mkdir(parents=True, exist_ok=False)
    refs = dict(A=SPEC["base"], B=SPEC["candidate"])
    bins = {arm: build_cli(ref, out / arm, go, env) for arm, ref in refs.items()}
    result = dict(
        cpu=SPEC["cpu"],
        go=SPEC["go"],
        builds={arm: dict(runtime=refs[arm], sha256=probe.sha(binary)) for arm, binary in bins.items()},
        cases=[],
    )
    for model, snapshot in snapshots.items():
        start, ready, _ = golden(model)
        vocab = ready["head_shape"][0]
        prompt = ready["prompts"][0][:8]
        formats = ["q4-mixed", "q4"] if model == "gpt2" else ["q4-mixed"]
        with TemporaryDirectory(dir=out) as directory:
            stage(snapshot, Path(directory), start["files"])
            for storage in formats:
                flags = [
                    "-context",
                    "128",
                    "-prefill-chunk",
                    "2",
                    "-threads",
                    "4",
                    "-kv-format",
                    "f16",
                    "-weight-format",
                    storage,
                    "-weight-mib",
                    "8192",
                    "-ids",
                    ",".join(map(str, prompt)),
                    "-max-tokens",
                    "4",
                    "-logits",
                ]
                case = dict(model=model, revision=start["revision"], flags=flags, vocab=vocab, outputs={})
                result["cases"].append(case)
                modes = [("A", None), ("B", None)]
                if model != "qwen25" and storage == "q4-mixed":
                    modes.extend([("B", "0"), ("B", "all+attention")])
                for arm, mode in modes:
                    setting = "unset" if mode is None else mode
                    proc_env = env if mode is None else dict(env, MONOLITH_Q4_FFN_NEON=mode)
                    cmd = [bins[arm], "infer-hf", "-hf-model", directory, *flags]
                    output = json.loads(subprocess.check_output(cmd, env=proc_env, timeout=360))
                    rows, ids = output["logits"], output["token_ids"]
                    if (
                        len(rows) != 4
                        or len(ids) != 4
                        or any(len(row) != vocab for row in rows)
                        or any(not math.isfinite(x) for row in rows for x in row)
                        or any(type(i) is not int or not 0 <= i < vocab for i in ids)
                    ):
                        raise ValueError("incomplete CLI output")
                    value = dict(
                        ids=ids,
                        logits_sha256_le_f32=[hashlib.sha256(array("f", row)).hexdigest() for row in rows],
                    )
                    case["outputs"][arm + "/" + setting] = value
                    (out / "cli.json").write_text(json.dumps(result, indent=2) + "\n")
                    if value != case["outputs"]["A/unset"]:
                        raise ValueError(f"{model} {storage} {arm}/{setting}: CLI output differs")
                print(model, storage, ids, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("llama", "qwen", "gpt2", "out"):
        cli.add_argument(name, type=lambda s: Path(s).resolve())
    cli.add_argument("--go", default="go")
    args = cli.parse_args()
    run(dict(zip(("llama32-3b", "qwen25", "gpt2"), (args.llama, args.qwen, args.gpt2))), args.out, args.go)
