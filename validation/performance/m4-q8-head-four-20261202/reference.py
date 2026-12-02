#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Witness the selected Q8 kernel and hash all real head inputs and outputs."""
import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-down-four-outputs-20261202"))
import measure_tiles as tiles

down, probe = tiles.down, tiles.probe
NATIVE = "cmd/monolith/q8_head_darwin_arm64.go"
RESIDENT = "cmd/monolith/resident_test.go"
HOOK = "cmd/monolith/head_reference_test.go"
MODEL = "llama32-3b"


def read(path):
    return json.loads(path.read_bytes())


def write(path, obj):
    with path.open("x") as stream:
        print(json.dumps(obj, indent=2, allow_nan=False), file=stream)


def build(arm, fixture, out, go):
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != tiles.SPEC["go"]:
        raise ValueError("wrong Go toolchain")
    revision = read(HERE / "protocol.json")[arm]
    files = down.sources(fixture, revision)
    source = files[NATIVE]
    sites = [(2, b"a, b, c, d := dotQ8HeadNEON(")]
    if arm == "candidate":
        sites.append((4, b"dotQ8HeadFourNEON(x0, x1,"))
    for tile, line in sites:
        source = tiles.replace_once(source, line, f"observedHeadTiles[{tile}].Add(1)\n".encode() + line)
    files[NATIVE] = source
    files[HOOK] = (HERE / "reference.go.txt").read_bytes()
    files[RESIDENT] = tiles.replace_once(files[RESIDENT], b'case "quit":',
        b'case "head-reference":\nreply(observeHead(t,ctx,c,req.Sessions))\ncase "quit":')
    manifest = down.compile_files(files, out, go, env)
    write(out / "manifest.json", dict(manifest, arm=arm, revision=revision, driver=probe.sha(Path(__file__)),
                                      toolchain=tiles.SPEC["go"]))


def validate(report, manifest):
    arm = manifest["arm"]
    _, ready, warm = tiles.parent.golden(MODEL)
    if (manifest["revision"] != read(HERE / "protocol.json")[arm] or manifest["toolchain"] != tiles.SPEC["go"]
        or manifest["sources"][HOOK] != probe.sha(HERE / "reference.go.txt")
        or manifest["driver"] != probe.sha(Path(__file__)) or report["binary"] != manifest["binary"]
        or not tiles.same(report["ready"], ready) or set(report["cases"]) != {"1", "2"}
        or report.get("exit") != 0):
        raise ValueError("wrong head observation or executable")
    for n in (1, 2):
        case = report["cases"][str(n)]
        if (not tiles.same(case["warm"], warm[n]) or not tiles.same(case["signature"], warm[n]["decode"])
            or len(case["calls"]) != 7):
            raise ValueError("head replay differs from reference")
        four = arm == "candidate" and n == 2
        for call in case["calls"]:
            if (any(not re.fullmatch(r"[0-9a-f]{64}", call[k]) for k in ("input_sha256", "output_sha256"))
                or not tiles.same([call["pair_calls"], call["four_calls"]], [0, 32064] if four else [64128, 0])):
                raise ValueError("wrong head tile calls or digest")


def verify():
    a, b = (read(HERE / f) for f in ("reference.json", "routing.json"))
    for arm, report, filename in (("release", a, "reference-build.json"), ("candidate", b, "routing-build.json")):
        manifest = read(HERE / filename)
        if manifest["arm"] != arm or report["build"] != probe.sha(HERE / filename):
            raise ValueError("wrong head observation manifest")
        validate(report, manifest)
    for n in ("1", "2"):
        for left, right in zip(a["cases"][n]["calls"], b["cases"][n]["calls"]):
            if any(left[k] != right[k] for k in ("input_sha256", "output_sha256")):
                raise ValueError("real inputs or complete logits differ")
    return {"passed": True}


def run(snapshot, build_dir, out):
    man = build_dir / "manifest.json"
    binary = build_dir / "resident.test"
    manifest = read(man)
    if probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != tiles.SPEC["cpu"]:
        raise ValueError("requires Apple M4")
    if probe.sha(binary) != manifest["binary"]:
        raise ValueError("wrong witness executable")
    start, ready, warm = tiles.parent.golden(MODEL)
    report = dict(build=probe.sha(man), binary=manifest["binary"], cases={})
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(dir=out) as temp, (out / "stderr.log").open("xb") as stderr:
        tiles.parent.stage(snapshot, Path(temp), start["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=temp,
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
        child = probe.Worker(binary, env, stderr)
        try:
            report["ready"] = child.receive(300)
            if not tiles.same(report["ready"], ready):
                raise ValueError("resident model differs")
            for n in (1, 2):
                case = dict(sessions=n, prefix=128, kv="f16")
                checkpoint = child.ask("prepare", case, 300)
                if not tiles.same(checkpoint, warm[n]):
                    raise ValueError("checkpoint differs")
                result = child.ask("head-reference", case, 180)
                report["cases"][str(n)] = dict(result, warm=checkpoint)
            if child.ask("quit") != {"stopped": True}:
                raise ValueError("unclean witness stop")
            report["exit"] = child.proc.wait(10)
        finally:
            child.stop()
    write(out / "observation.json", report)
    validate(report, manifest)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_subparsers(dest="action", required=True)
    build_args = modes.add_parser("build")
    build_args.add_argument("arm", choices=("release", "candidate"))
    for arg in ("fixture", "out"):
        build_args.add_argument(arg, type=Path)
    build_args.add_argument("--go", default="go")
    r = modes.add_parser("run")
    for arg in ("snapshot", "build_dir", "out"):
        r.add_argument(arg, type=Path)
    modes.add_parser("verify")
    args = p.parse_args()
    if args.action == "build":
        build(args.arm, args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        run(args.snapshot.resolve(), args.build_dir.resolve(), args.out.resolve())
    else:
        print(json.dumps(verify()))
