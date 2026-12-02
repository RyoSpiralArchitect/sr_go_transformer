#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Profile four two-session Llama replays from the verified #99 release."""
import argparse
import gzip
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-compact-down-four-20261202"
sys.path.insert(0, str(PRIOR))
from compact import down, probe, tiles

BASE = "9e53dff39d89189d331d7b7bd8ae3ea754bef962"


def run(fixture, snapshot, out, go):
    env = probe.isolated_go_environment()
    spec = tiles.SPEC
    if probe.command(go, "version", env=env) != spec["go"]:
        raise ValueError("use the pinned Darwin arm64 compiler")
    if probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != spec["cpu"]:
        raise ValueError("requires the Apple M4")
    out.mkdir(parents=True, exist_ok=False)
    build = out / "profile-build"
    manifest = down.compile_files(down.sources(fixture, BASE), build, go, env)
    expected = json.loads((PRIOR / "builds.json").read_bytes())["B"]
    if any(manifest[key] != expected[key] for key in ("binary", "sources")):
        raise ValueError("profile executable differs from release")
    start, ready, warms = tiles.parent.golden("llama32-3b")
    case = dict(sessions=2, prefix=128, kv="f16")
    with TemporaryDirectory(dir=out) as temp, (out / "stderr.log").open("xb") as stderr:
        tiles.parent.stage(snapshot, Path(temp), start["files"])
        env.update(MONOLITH_RESIDENT_MODEL=temp, MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS),
                   MONOLITH_M4_GPT2="0", MONOLITH_PROFILE_PATH=str(out / "release"))
        child = probe.Worker(build / "resident.test", env, stderr)
        try:
            if child.receive(300) != ready or child.ask("prepare", case, 300) != warms[2]:
                raise ValueError("model geometry or warm signature differs")
            sigs = child.ask("profile", case, 240)
            if sigs != [warms[2]["decode"]] * 4:
                raise ValueError("profile output differs")
            if child.ask("quit") != {"stopped": True} or child.proc.wait(10):
                raise ValueError("unclean exit")
        finally:
            child.stop()
    profile = out / "release-2.pprof"
    portable = out / "release-2.pb.gz"
    subprocess.run([go, "tool", "pprof", "-proto", "-output", str(portable), "resident.test", str(profile)],
                   cwd=build, env=env, check=True)
    if b"/Users/" in gzip.decompress(portable.read_bytes()):
        raise ValueError("portable profile includes a local path")
    top = subprocess.check_output([go, "tool", "pprof", "-top", "-flat", "-unit=ms", "-nodefraction=0",
                                   "-nodecount=0", "resident.test", str(portable)], cwd=build, env=env, text=True)
    total = int(re.search(r"Total samples = (\d+)ms", top)[1])
    functions = {}
    for line in top.splitlines():
        parts = line.split(maxsplit=5)
        if len(parts) == 6 and re.fullmatch(r"\d+ms", parts[0]):
            fn = parts[5].removesuffix(" (inline)")
            functions[fn] = functions.get(fn, 0) + int(parts[0][:-2])
    if sum(functions.values()) != total:
        raise ValueError("incomplete profile")
    result = dict(revision=BASE, binary=manifest["binary"], model=start["revision"], case=case, replays=4,
                  profile_sha256=probe.sha(portable), total_cpu_ms=total, flat_cpu_ms=functions)
    (out / "profile.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture", "snapshot", "out"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--go", default="go")
    args = cli.parse_args()
    run(args.fixture.resolve(), args.snapshot.resolve(), args.out.resolve(), args.go)
