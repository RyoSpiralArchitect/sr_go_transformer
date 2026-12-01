#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare all four greedy logit vectors through ordinary offline CLI binaries."""

import argparse
from array import array
import hashlib
import json
import math
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from build import HERE, build, probe
from measure import stage
from verify_cli import build_cli

REVIEWED = "a0cd209e9fd330457111b4b2052760d54b4e3b1e"
CASES = {
    "llama32-3b": [("q4-mixed", ""), ("q4-mixed", "all+attention")],
    "qwen25": [("q8", "")],
    "gpt2": [("q8", ""), ("f32", "")],
}


def text_digest(binary, go):
    # The two source revisions differ by the reviewer's one-line comment.
    # Go's build ID includes source hashes. Compare the instruction section.
    header = subprocess.check_output(["otool", "-l", binary], text=True)
    section = re.search(
        r"sectname __text\s+segname __TEXT\s+addr 0x[0-9a-f]+\s+size (0x[0-9a-f]+)\s+offset (\d+)", header
    )
    if not section:
        raise ValueError("missing Mach-O text section")
    size, offset = int(section[1], 16), int(section[2])
    with binary.open("rb") as f:
        f.seek(offset)
        instructions = f.read(size)
    if len(instructions) != size or not size:
        raise ValueError("incomplete instruction section")
    build_id = subprocess.check_output([go, "tool", "buildid", binary]).strip()
    marker = b'\xff Go build ID: "' + build_id + b'"\n \xff'
    if not build_id or not instructions.startswith(marker):
        raise ValueError("unexpected Mach-O Go build ID header")
    instructions = instructions[len(marker) :]
    return dict(bytes=len(instructions), sha256=hashlib.sha256(instructions).hexdigest())


def check(snapshots, out, go, resident_artifacts):
    spec = json.loads((HERE / "protocol.json").read_bytes())
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    env = dict(
        probe.isolated_go_environment(), GOOS="darwin", GOARCH="arm64", GOARM64="v8.0", HF_HUB_OFFLINE="1"
    )
    if (
        probe.command(go, "version", env=env) != spec["go"]
        or probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != spec["cpu"]
        or sys.byteorder != "little"
        or array("f").itemsize != 4
    ):
        raise ValueError("unexpected host or toolchain")
    out.mkdir(parents=True, exist_ok=False)
    refs = {"A": spec["base"], "B": REVIEWED}
    binaries = {arm: build_cli(ref, out / arm, go, env) for arm, ref in refs.items()}
    result = dict(
        go=spec["go"],
        cpu=spec["cpu"],
        builds={arm: dict(runtime=refs[arm], sha256=probe.sha(binary)) for arm, binary in binaries.items()},
        cases=[],
    )
    measured = build_cli(spec["candidate"], out / "timed-source", go, env)
    text_hashes = {"timed_source": text_digest(measured, go), "reviewed": text_digest(binaries["B"], go)}
    if text_hashes["timed_source"] != text_hashes["reviewed"]:
        raise ValueError("ordinary CLI instructions changed after measurement")
    result["candidate_text"] = dict(
        timed_revision=spec["candidate"], reviewed_revision=REVIEWED, **text_hashes
    )
    measured_probe = resident_artifacts / "B" / "resident.test"
    if probe.sha(measured_probe) != manifest["builds"]["B"]["sha256"]:
        raise ValueError("unexpected timed resident binary")
    reviewed_probe, _ = build(REVIEWED, out / "reviewed-probe", go)
    sections = {
        "timed_source": text_digest(measured_probe, go),
        "reviewed": text_digest(reviewed_probe, go),
    }
    if sections["timed_source"] != sections["reviewed"]:
        raise ValueError("resident instructions changed after measurement")
    result["resident_text"] = sections
    for model, snapshot in snapshots.items():
        with (HERE / f"{model}.jsonl").open() as events:
            next(events)
            info = json.loads(next(events))["result"]
        vocab = info["ready"]["config"]["vocab"]
        prompt = info["prompts"][0][:8]
        with TemporaryDirectory(dir=out) as directory:
            stage(snapshot, Path(directory), manifest["models"][model]["files"])
            for storage, mode in CASES[model]:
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
                record = dict(
                    model=model,
                    revision=manifest["models"][model]["revision"],
                    flags=flags,
                    q4_neon=mode,
                    vocab=vocab,
                    outputs={},
                )
                result["cases"].append(record)
                for arm, binary in binaries.items():
                    cmd = [binary, "infer-hf", "-hf-model", directory, *flags]
                    output = json.loads(
                        subprocess.check_output(cmd, env=dict(env, MONOLITH_Q4_FFN_NEON=mode), timeout=360)
                    )
                    rows, ids = output["logits"], output["token_ids"]
                    if (
                        len(rows) != 4
                        or len(ids) != 4
                        or any(len(row) != vocab for row in rows)
                        or any(not math.isfinite(x) for row in rows for x in row)
                        or any(not 0 <= i < vocab for i in ids)
                    ):
                        raise ValueError("incomplete or nonfinite logits")
                    hashes = [hashlib.sha256(array("f", row)).hexdigest() for row in rows]
                    record["outputs"][arm] = dict(ids=ids, logits_sha256_le_f32=hashes)
                    (out / "cli.json").write_text(json.dumps(result, indent=2) + "\n")
                if record["outputs"]["A"] != record["outputs"]["B"]:
                    raise ValueError(f"{model} {storage} {mode} CLI output differs")
                print(model, storage, mode or "default", record["outputs"]["A"]["ids"], flush=True)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("llama", "qwen", "gpt2", "output"):
        cli.add_argument(name, type=lambda s: Path(s).resolve())
    cli.add_argument("--go", default="go")
    cli.add_argument("--resident-artifacts", required=True, type=lambda s: Path(s).resolve())
    args = cli.parse_args()
    check(
        dict(zip(CASES, (args.llama, args.qwen, args.gpt2))), args.output, args.go, args.resident_artifacts
    )
