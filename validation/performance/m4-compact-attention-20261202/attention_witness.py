#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Observe actual native dot calls and activation bits in untimed Llama decode."""

import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-compact-down-four-20261202"))
from ffn_witness import down, prior, probe, replace, require, same

HOOK = "cmd/monolith/attention_witness_test.go"
RUNTIME = "cmd/monolith/monolith.go"
RESIDENT = "cmd/monolith/resident_test.go"
SITES = (("q", "w.Q", "input", "b.Q", 3072), ("k", "w.K", "input", "b.K", 1024),
         ("v", "w.V", "input", "b.V", 1024), ("o", "w.Q", "w.A", "b.O", 3072))


def hook(arm):
    flag = "true" if arm == "B" else "false"
    return (HERE / "attention_witness.go.txt").read_bytes() + f"\nconst witnessFourAttention = {flag}\n".encode()


def instrument(files, arm):
    sites = ["linearIntoWithExecutor"]
    if arm == "B":
        sites.append("linearQ4FourInto")
    for i, (_, dst, src, weight, _) in enumerate(SITES):
        for fn in sites:
            call = f"{fn}(executor, {dst}, {src}, {weight}, n)"
            wrapped = (f"enterAttentionSite({i}, l, n, {src}, {weight})\n{call}\n"
                       f"leaveAttentionSite({i}, {dst}, {weight})")
            files[RUNTIME] = replace(files[RUNTIME], call.encode(), wrapped.encode())
    files[RESIDENT] = replace(files[RESIDENT], b'case "quit":',
                              b'case "attention-witness":\nreply(witnessAttention(t,ctx,c,req.Sessions))\ncase "quit":')
    files[HOOK] = hook(arm)


def build(fixture, out, go):
    protocol = json.loads((HERE / "protocol.json").read_bytes())
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == prior.SPEC["go"], "wrong Go toolchain")
    out.mkdir(parents=True, exist_ok=False)
    manifest = dict(protocol=probe.sha(HERE / "protocol.json"), driver=probe.sha(Path(__file__)), arms={})
    for arm, key in (("A", "release"), ("B", "candidate")):
        revision = protocol[key]
        files = down.sources(fixture, revision)
        instrument(files, arm)
        manifest["arms"][arm] = dict(revision=revision, **down.compile_files(files, out / arm, go, env))
    (out / "witness-builds.json").write_text(json.dumps(manifest, indent=2) + "\n")


def pinned():
    pins = json.loads((HERE / "pins.json").read_bytes())
    protocol = json.loads((HERE / "protocol.json").read_bytes())
    manifest = HERE / "witness-builds.json"
    require(probe.sha(manifest) == pins["witness_builds"] and probe.sha(HERE / "protocol.json") == pins["protocol"],
            "wrong attention witness or protocol")
    build = json.loads(manifest.read_bytes())
    require(build["protocol"] == pins["protocol"] and build["driver"] == probe.sha(Path(__file__)),
            "wrong attention collector")
    for arm, key in (("A", "release"), ("B", "candidate")):
        ident = build["arms"][arm]
        require(ident["revision"] == protocol[key] and ident["sources"][HOOK] == probe.digests({HOOK: hook(arm)})[HOOK],
                "wrong witness source or revision")
    return pins["witness_builds"], build["arms"]


def verify(path):
    builds, identities = pinned()
    _, ready, warm = prior.parent.golden(prior.SPEC["model"])
    rows = iter(map(json.loads, path.read_bytes().splitlines()))
    require(same(next(rows, None), dict(event="start", builds=builds)), "wrong witness identity")
    reference, counts = {}, {}
    for arm in "AB":
        counts[arm] = {}
        for n in (1, 2):
            row = next(rows, {})
            expected = dict(event="forward", arm=arm, sessions=n, binary=identities[arm]["binary"],
                            ready=ready, warm=warm[n])
            require(all(same(row.get(k), v) for k, v in expected.items()), "wrong checkpoint or binary")
            obs = row["witness"]
            require(same(obs["signature"], warm[n]["decode"]), "full decode signature differs")
            require(set(obs["sites"]) == {site[0] for site in SITES}, "wrong attention sites")
            hashes, counts[arm][str(n)] = {}, {}
            for name, _, _, _, outputs in SITES:
                site = obs["sites"][name]
                hashes[name] = {k: site[k] for k in ("inputs", "outputs")}
                require(all(isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v) for v in hashes[name].values()),
                        "invalid activation hash")
                boundaries = 7 * 28
                calls = dict(single_calls=boundaries * (outputs // 4) if n == 1 else 0,
                             pair_calls=boundaries * (outputs // 2) if n == 2 and arm == "A" else 0,
                             four_calls=boundaries * (outputs // 4) if n == 2 and arm == "B" else 0)
                require(same(site, dict(hashes[name], boundaries=boundaries, **calls)), "wrong actual calls or boundaries")
                counts[arm][str(n)][name] = calls
            require(hashes["q"]["inputs"] == hashes["k"]["inputs"] == hashes["v"]["inputs"], "Q/K/V inputs differ")
            if arm == "A":
                reference[n] = hashes
            else:
                require(hashes == reference[n], "per-site inputs or outputs differ from release")
        require(same(next(rows, None), dict(event="exit", arm=arm, code=0)), "missing clean witness exit")
    stop = object()
    require(next(rows, stop) is stop, "trailing witness events")
    return dict(passed=True, journal_sha256=probe.sha(path), counts=counts)


def run(snapshot, builds, out):
    digest, identities = pinned()
    require(probe.sha(builds / "witness-builds.json") == digest, "wrong witness build manifest")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == prior.SPEC["cpu"],
            "native Apple M4 required")
    start, ready, warms = prior.parent.golden(prior.SPEC["model"])
    out.mkdir(parents=True, exist_ok=False)
    path = out / "attention-witness.jsonl"
    with path.open("x", buffering=1) as log, TemporaryDirectory(dir=out) as tmp:
        def emit(**fields):
            print(json.dumps(fields, separators=(",", ":"), allow_nan=False), file=log)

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
                    for n in (1, 2):
                        case = dict(sessions=n, prefix=128, kv="f16")
                        warm = child.ask("prepare", case, 300)
                        require(same(warm, warms[n]), "wrong preparation signature")
                        obs = child.ask("attention-witness", case, 300)
                        emit(event="forward", arm=arm, sessions=n, binary=identities[arm]["binary"],
                             ready=observed, warm=warm, witness=obs)
                    require(child.ask("quit") == {"stopped": True} and child.proc.wait(10) == 0,
                            "unclean witness exit")
                    emit(event="exit", arm=arm, code=0)
                finally:
                    child.stop()
    return verify(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name, args in (("build", ("fixture", "out")), ("run", ("llama", "builds", "out")), ("score", ("journal",))):
        command = sub.add_parser(name)
        for arg in args:
            command.add_argument(arg, type=Path)
        if name == "build":
            command.add_argument("--go", default="go")
    args = parser.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    else:
        result = (run(args.llama.resolve(), args.builds.resolve(), args.out.resolve()) if args.action == "run"
                  else verify(args.journal.resolve()))
        print(json.dumps(result, indent=2))
