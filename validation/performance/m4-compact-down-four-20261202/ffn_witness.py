#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Count actual pair and four-output kernels at each Llama FFN boundary."""

import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-down-four-outputs-20261202"))
import measure_tiles as prior

down, probe = prior.down, prior.probe
same, replace = prior.same, prior.replace_once
SITES = (("gate", "w.G", "input", "b.Gate", 8192),
         ("up", "w.U", "input", "b.Up", 8192),
         ("down", "w.Q", "w.G", "b.Down", 3072))
NATIVE = b"""
func installFourWitness(o *ffnObservation) func() {
    dot := q4FFNFourDot
    if dot == nil {panic("missing candidate FFN native dot")}
    o.fourEnabled = true
    q4FFNFourDot = func(x,z []float32,p []byte,s []float32,a,b *[4]float32) {
        if o.active < 0 {panic("four-output native call outside the watched sites")}
        o.fours.Add(1)
        dot(x,z,p,s,a,b)
    }
    return func(){q4FFNFourDot=dot}
}
"""
BASE = b"\nfunc installFourWitness(*ffnObservation) func() {return func(){}}\n"
HOOK = "cmd/monolith/ffn_witness_test.go"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def spec():
    return json.loads((HERE / "protocol.json").read_bytes())


def build(fixture, out, go):
    protocol = spec()
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == prior.SPEC["go"], "wrong Go toolchain")
    out.mkdir(parents=True, exist_ok=False)
    manifest = dict(protocol=probe.sha(HERE / "protocol.json"), driver=probe.sha(Path(__file__)), arms={})
    for arm, ref in (("A", protocol["release"]), ("B", protocol["candidate"])):
        files = down.sources(fixture, ref)
        runtime, resident = "cmd/monolith/monolith.go", "cmd/monolith/resident_test.go"
        for idx, (_, dst, src, weight, _) in enumerate(SITES):
            args = f"executor, {dst}, {src}, {weight}, n"
            calls = [f"linearIntoWithExecutor({args})"]
            if arm == "B":
                calls.append(f"linearDecodeFFN({args}, sessions)")
            for call in calls:
                observed = (f"enterFFNSite({idx}, l, n, {src}, {weight})\n{call}\n"
                            f"leaveFFNSite({idx}, {dst}, {weight})")
                files[runtime] = replace(files[runtime], call.encode(), observed.encode())
        files[resident] = replace(files[resident], b'case "quit":',
                                  b'case "ffn-witness":\nreply(witnessFFN(t,ctx,c,req.Sessions))\ncase "quit":')
        files[HOOK] = (HERE / "ffn_witness.go.txt").read_bytes() + (NATIVE if arm == "B" else BASE)
        manifest["arms"][arm] = dict(revision=ref, **down.compile_files(files, out / arm, go, env))
    (out / "witness-builds.json").write_text(json.dumps(manifest, indent=2) + "\n")


def pinned():
    pins = json.loads((HERE / "pins.json").read_bytes())
    path = HERE / "witness-builds.json"
    require(probe.sha(path) == pins["witness_builds"] and
            probe.sha(HERE / "protocol.json") == pins["protocol"], "unrecognized witness/protocol")
    manifest, protocol = json.loads(path.read_bytes()), spec()
    require(manifest["protocol"] == pins["protocol"] and manifest["driver"] == probe.sha(Path(__file__)),
            "wrong witness collector or protocol")
    for arm, key in (("A", "release"), ("B", "candidate")):
        expected_hook = (HERE / "ffn_witness.go.txt").read_bytes() + (NATIVE if arm == "B" else BASE)
        identity = manifest["arms"][arm]
        require(identity["revision"] == protocol[key] and
                identity["sources"][HOOK] == probe.digests({HOOK: expected_hook})[HOOK],
                "witness revision or Go hook differs")
    return pins["witness_builds"], manifest["arms"]


def verify(path):
    builds, identities = pinned()
    _, ready, warms = prior.parent.golden(prior.SPEC["model"])
    rows = iter(map(json.loads, path.read_bytes().splitlines()))
    require(same(next(rows, None), dict(event="start", builds=builds)), "wrong witness identity")
    # The released Down operand/hash pair was captured independently in #96.
    old = down.HERE / "witness.jsonl"
    require(probe.sha(old) == prior.parent.SPEC["parent_witness_sha256"], "prior Down witness changed")
    expected_down = {r["sessions"]: r["witness"] for r in map(json.loads, old.read_bytes().splitlines())
                     if r["arm"] == "A"}
    reference, counts = {}, {}
    for arm in "AB":
        counts[arm] = {}
        for n in (1, 2):
            row = next(rows, {})
            fields = dict(event="forward", arm=arm, sessions=n, binary=identities[arm]["binary"],
                          ready=ready, warm=warms[n])
            require(all(same(row.get(k), v) for k, v in fields.items()), "wrong FFN binary or checkpoint")
            obs = row["witness"]
            require(same(obs["signature"], warms[n]["decode"]), "ordinary decode signatures differ")
            hashes, counts[arm][str(n)] = {}, {}
            for name, _, _, _, outputs in SITES:
                site = obs["sites"][name]
                hashes[name] = {k: site[k] for k in ("inputs", "outputs")}
                require(all(isinstance(v,str) and re.fullmatch(r"[0-9a-f]{64}", v) for v in hashes[name].values()),
                        "invalid activation digest")
                pair = 7*28*(outputs//2) if n == 2 and arm == "A" else 0
                four = 7*28*(outputs//4) if n == 2 and arm == "B" else 0
                require(same(site, dict(hashes[name], boundaries=7*28, pair_calls=pair, four_calls=four)),
                        "invalid per-site boundaries or actual native calls")
                counts[arm][str(n)][name] = dict(pair=pair, four=four)
            require(hashes["down"] == {k: expected_down[n][k] for k in ("inputs","outputs")},
                    "real Down boundaries differ from the prior release")
            if arm == "A":
                reference[n] = hashes
            else:
                require(reference[n] == hashes, "full FFN input/output bits differ from release")
        require(same(next(rows,None), dict(event="exit", arm=arm, code=0)), "missing clean witness exit")
    stop = object()
    require(next(rows,stop) is stop, "trailing witness events")
    return dict(passed=True, journal_sha256=probe.sha(path), counts=counts)


def run(snapshot, builds, out):
    digest, identities = pinned()
    require(probe.sha(builds / "witness-builds.json") == digest, "wrong witness build manifest")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == prior.SPEC["cpu"],
            "native Apple M4 required")
    start, ready, warms = prior.parent.golden(prior.SPEC["model"])
    out.mkdir(parents=True, exist_ok=False)
    path = out / "ffn-witness.jsonl"
    with path.open("x", buffering=1) as log, TemporaryDirectory(dir=out) as tmp:
        def emit(**fields):
            print(json.dumps(fields,separators=(",",":"),allow_nan=False), file=log)

        prior.parent.stage(snapshot, Path(tmp), start["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=tmp,
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
        emit(event="start", builds=digest)
        for arm in "AB":
            binary = builds / arm / "resident.test"
            require(probe.sha(binary) == identities[arm]["binary"], "wrong native executable")
            with (out / (arm + ".log")).open("xb") as stderr:
                child = probe.Worker(binary, env, stderr)
                try:
                    observed = child.receive(300)
                    require(same(observed, ready), "wrong ready signature")
                    for n in (1,2):
                        case = dict(sessions=n, prefix=128, kv="f16")
                        warm = child.ask("prepare",case,300)
                        require(same(warm,warms[n]), "wrong preparation signature")
                        obs = child.ask("ffn-witness",case,300)
                        emit(event="forward", arm=arm, sessions=n, binary=identities[arm]["binary"],
                             ready=observed, warm=warm, witness=obs)
                    require(child.ask("quit") == {"stopped": True} and child.proc.wait(10) == 0,
                            "unclean model exit")
                    emit(event="exit", arm=arm, code=0)
                finally:
                    child.stop()
    return verify(path)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    for name, args in (("build", ("fixture","out")), ("run", ("llama","builds","out")), ("score", ("journal",))):
        parser = sub.add_parser(name)
        for arg in args:
            parser.add_argument(arg, type=Path)
        if name == "build":
            parser.add_argument("--go", default="go")
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(),args.out.resolve(),args.go)
    else:
        result = (run(args.llama.resolve(),args.builds.resolve(),args.out.resolve()) if args.action == "run"
                  else verify(args.journal.resolve()))
        print(json.dumps(result,indent=2))
