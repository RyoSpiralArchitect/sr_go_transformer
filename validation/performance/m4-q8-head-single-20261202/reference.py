#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay seven real head inputs and count the ordinary single- and two-row kernels."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-four-20261202"
spec = importlib.util.spec_from_file_location("paired_head_reference", PRIOR / "reference.py")
paired = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = paired
spec.loader.exec_module(paired)
tiles, probe, down = paired.tiles, paired.probe, paired.down
read, write = paired.read, paired.write
NAMES = {"A": "reference", "B": "ablation", "C": "routing"}


def build(arm, fixture, out, go):
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != tiles.SPEC["go"]:
        raise ValueError("wrong native compiler")
    revision = read(HERE / "protocol.json")["revisions"][arm]
    files = down.sources(fixture, revision)
    # The A witness is exactly #101's adopted binary, including its ordinary dispatch.
    if arm == "A":
        paired.build("candidate", fixture, out, go)
        expected = read(PRIOR / "routing-build.json")
        if read(out / "manifest.json") != expected:
            raise ValueError("wrong release witness binary")
        return
    src = files[paired.NATIVE]
    symbol = b"dotQ8HeadSinglePairNEON(x0, weights, scales," if arm == "B" else b"dotQ8HeadSingleFourNEON(x0, weights, scales,"
    sites = [(b"a, b, c, d := dotQ8HeadNEON(", 2), (b"dotQ8HeadFourNEON(x0, x1,", 4), (symbol, 1)]
    for anchor, index in sites:
        src = tiles.replace_once(src, anchor, f"observedHeadTiles[{index}].Add(1)\n".encode() + anchor)
    files[paired.NATIVE] = src
    files[paired.RESIDENT] = tiles.replace_once(files[paired.RESIDENT], b'case "quit":',
        b'case "head-reference":\nreply(observeHead(t,ctx,c,req.Sessions))\ncase "quit":')
    hook = (PRIOR / "reference.go.txt").read_bytes()
    hook = tiles.replace_once(hook, b"observedHeadTiles[2].Store(0)", b"observedHeadTiles[1].Store(0)\nobservedHeadTiles[2].Store(0)")
    hook = tiles.replace_once(hook, b'"pair_calls":', b'"single_calls": observedHeadTiles[1].Load(), "pair_calls":')
    files[paired.HOOK] = hook
    manifest = down.compile_files(files, out, go, env)
    write(out / "manifest.json", dict(manifest, revision=revision, arm=arm, driver=probe.sha(Path(__file__)),
                                      toolchain=tiles.SPEC["go"]))


def validate(arm, report, manifest, digest):
    previous = read(PRIOR / "routing.json")
    if arm == "A":
        if not tiles.same(previous, report) or manifest != read(PRIOR / "routing-build.json"):
            raise ValueError("release replay differs from the adopted #101 witness")
        paired.validate(report, manifest)
    elif (manifest["revision"] != read(HERE / "protocol.json")["revisions"][arm] or manifest["arm"] != arm
          or manifest["driver"] != probe.sha(Path(__file__)) or manifest["toolchain"] != tiles.SPEC["go"]):
        raise ValueError("incorrect candidate witness identity")
    if (report["binary"] != manifest["binary"] or report["build"] != digest or report["exit"] != 0
        or not tiles.same(report["ready"], previous["ready"]) or set(report["cases"]) != {"1", "2"}):
        raise ValueError("wrong model or witness executable")
    for n in (1, 2):
        case, ref = (v["cases"][str(n)] for v in (report, previous))
        if len(case["calls"]) != 7 or any(not tiles.same(case[k], ref[k]) for k in ("warm", "signature")):
            raise ValueError("checkpoint or decode signature differs")
        for call, original in zip(case["calls"], ref["calls"]):
            if any(call[k] != original[k] for k in ("input_sha256", "output_sha256")):
                raise ValueError("normalized activation or complete logits differ")
            if arm != "A":
                counts = [call[k] for k in ("pair_calls", "four_calls", "single_calls")]
                expected = [0, 32064, 0] if n == 2 else [0, 0, 64128 if arm == "B" else 32064]
                if not tiles.same(counts, expected):
                    raise ValueError("wrong native kernel in the ordinary decoder")


def verify():
    for arm, name in NAMES.items():
        manifest = HERE / (name + ".build.json")
        validate(arm, read(HERE / (name + ".json")), read(manifest), probe.sha(manifest))
    return {"passed": True}


def collect(arm, snapshot, build_dir, dest):
    if arm == "A":
        paired.run(snapshot, build_dir, dest)
    else:
        man, binary = build_dir / "manifest.json", build_dir / "resident.test"
        manifest = read(man)
        if (probe.sha(binary) != manifest["binary"] or
            probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != tiles.SPEC["cpu"]):
            raise ValueError("unexpected executable or host")
        dest.mkdir(parents=True, exist_ok=False)
        start, ready, warm = tiles.parent.golden(paired.MODEL)
        report = dict(build=probe.sha(man), binary=manifest["binary"], cases={})
        with TemporaryDirectory(dir=dest) as tmp, (dest / "stderr.log").open("xb") as stderr:
            tiles.parent.stage(snapshot, Path(tmp), start["files"])
            env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=tmp,
                       MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
            worker = probe.Worker(binary, env, stderr)
            try:
                report["ready"] = worker.receive(300)
                if not tiles.same(report["ready"], ready):
                    raise ValueError("unexpected resident model")
                for n in (1, 2):
                    case = dict(sessions=n, prefix=128, kv="f16")
                    checkpoint = worker.ask("prepare", case, 300)
                    if not tiles.same(checkpoint, warm[n]):
                        raise ValueError("warm checkpoint differs")
                    obs = worker.ask("head-reference", case, 240)
                    report["cases"][str(n)] = dict(obs, warm=checkpoint)
                if worker.ask("quit") != {"stopped": True}:
                    raise ValueError("unclean model stop")
                report["exit"] = worker.proc.wait(10)
            finally:
                worker.stop()
        write(dest / "observation.json", report)
    man = build_dir / "manifest.json"
    validate(arm, read(dest / "observation.json"), read(man), probe.sha(man))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    for mode, names in (("build", ("fixture", "out")), ("run", ("snapshot", "build_dir", "out"))):
        sub = actions.add_parser(mode)
        sub.add_argument("arm", choices=NAMES)
        for name in names:
            sub.add_argument(name, type=Path)
        if mode == "build":
            sub.add_argument("--go", default="go")
    actions.add_parser("verify")
    args = cli.parse_args()
    if args.action == "build":
        build(args.arm, args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        collect(args.arm, args.snapshot.resolve(), args.build_dir.resolve(), args.out.resolve())
    else:
        print(json.dumps(verify()))
