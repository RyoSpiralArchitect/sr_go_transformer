#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare two ordinary M4 runtimes with fixed snapshots and balanced decode replays."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory

from build import HERE, PROFILE, build, probe

SPEC = HERE / "protocol.json"
def stage(snapshot, dest, files):
    for name, digest in files.items():
        source = (snapshot/name).resolve(strict=True)
        target = dest/name
        # Symlinks expose just the manifest even when the snapshot and run
        # directory live on different volumes. Weight bytes stay in place.
        target.symlink_to(source)
        if probe.sha(target) != digest:
            raise ValueError(f"snapshot hash differs for {name}")



def inputs():
    paths = [SPEC, HERE/"build.py", HERE/"measure.py", PROFILE, probe.CATALOG, probe.CORPUS,
             probe.FIXTURE, probe.PROBE, Path(probe.__file__), probe.SHARED/"run.py",
             probe.ROOT/"scripts/compare_inference.py", probe.ROOT/"scripts/quant_quality.py"]
    return {str(p.relative_to(probe.ROOT)): probe.sha(p) for p in paths}


def collect(model_id, snapshot, artifacts, out):
    spec = json.loads(SPEC.read_text())
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    if (platform.system(), platform.machine(), cpu) != ("Darwin", "arm64", spec["cpu"]):
        raise ValueError("requires the protocol host")
    if model_id not in spec["models"]:
        raise ValueError("unknown measurement model")
    entry = next(m for m in json.loads(probe.CATALOG.read_text())["models"] if m["id"] == model_id)
    builds = {a:json.loads((artifacts/a/"build.json").read_text()) for a in "AB"}
    for a, ref in (("A", spec["base"]), ("B", spec["candidate"])):
        b = builds[a]
        if (b["runtime"],b["go"],b["sha256"]) != (ref,spec["go"],probe.sha(artifacts/a/"resident.test")):
            raise ValueError(f"unexpected executable {a}")
    out.mkdir(parents=True, exist_ok=False)
    with (out/"events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=out) as weights:
        def emit(event, **fields):
            print(json.dumps(dict(event=event, **fields), separators=(",",":"), allow_nan=False), file=log)
        start = probe.memory()
        def observe():
            m = probe.memory()
            if m["free_percent"] < spec["limits"]["min_free_percent"] or m["swapouts"]-start["swapouts"] > spec["limits"]["max_new_swapouts"]:
                emit("memory_stop", memory=m)
                raise ValueError("host memory outside frozen limits")
            return m
        stage(snapshot, Path(weights), entry["files"])
        emit("start", cpu=cpu, model=model_id, revision=entry["revision"], files=entry["files"],
             inputs=inputs(), builds=builds, memory=start)
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=weights, MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS))
        expected, ready = {}, None
        for wave, design in enumerate(spec["waves"]):
            with ExitStack() as cleanup:
                workers = {}
                for arm in design["load"]:
                    observe()
                    diagnostic = cleanup.enter_context((out/f"{wave}-{arm}.log").open("xb"))
                    profile_env = dict(env, MONOLITH_PROFILE_PATH=str(out/arm))
                    worker = probe.Worker(artifacts/arm/"resident.test", profile_env, diagnostic)
                    cleanup.callback(worker.stop)
                    info = worker.receive(300)
                    emit("ready", wave=wave, arm=arm, result=info, memory=observe())
                    if info["native_q8"] != (arm == "B") or not info["q8_output"]:
                        raise ValueError("unexpected output kernel registration or storage")
                    common = {k:v for k,v in info.items() if k != "native_q8"}
                    if ready is not None and common != ready:
                        raise ValueError("loaded model or routing differs")
                    workers[arm], ready = worker, common
                for n in design["sessions"]:
                    case = dict(sessions=n,prefix=spec["prefix"],kv=spec["kv"])
                    print(f"{model_id} wave {wave+1}, {n} session(s)", flush=True)
                    for arm in design["load"]:
                        warm = workers[arm].ask("prepare",case,300)
                        emit("warm", wave=wave, arm=arm, sessions=n, result=warm, memory=observe())
                        if warm != expected.setdefault(n,warm):
                            raise ValueError("checkpoint or warm decode differs")
                    for rnd, order in enumerate(design["orders"]):
                        for label in (order if n == 1 else order[::-1]):
                            for repeat in range(spec["replays_per_sample"]):
                                result = workers[label.upper()].ask("decode",case)
                                emit("decode", wave=wave, sessions=n, round=rnd, label=label, repeat=repeat, result=result)
                                if result["Signature"] != expected[n]["decode"] or len(result["Ns"]) != spec["steps"]:
                                    raise ValueError("decode output differs")
                        emit("round_end", wave=wave, sessions=n, round=rnd, memory=observe())
                if model_id == "llama32-3b" and wave == len(spec["waves"])-1:
                    for n in design["sessions"]:
                        case = dict(sessions=n,prefix=spec["prefix"],kv=spec["kv"])
                        for arm in "AB":
                            if workers[arm].ask("prepare",case,300) != expected[n]:
                                raise ValueError("profile warmup differs")
                            signatures = workers[arm].ask("profile",case,240)
                            if signatures != [expected[n]["decode"]]*4:
                                raise ValueError("profile outputs differ")
                            emit("profile", arm=arm, sessions=n, sha256=probe.sha(out/f"{arm}-{n}.pprof"))
                for arm,worker in workers.items():
                    rss = worker.rss_kib()
                    if worker.ask("quit") != {"stopped":True} or worker.proc.wait(10):
                        raise ValueError("unclean worker exit")
                    emit("stopped", wave=wave, arm=arm, rss_kib=rss)
        emit("complete", memory=observe())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="op", required=True)
    b = sub.add_parser("build")
    b.add_argument("artifacts", type=Path)
    b.add_argument("--go", default="go")
    run = sub.add_parser("run")
    run.add_argument("model")
    for key in ("snapshot","artifacts","output"):
        run.add_argument(key, type=Path)
    args = cli.parse_args()
    if args.op == "build":
        spec = json.loads(SPEC.read_text())
        if probe.command(args.go,"version",env=probe.isolated_go_environment()) != spec["go"]:
            raise ValueError("unexpected compiler")
        for arm,ref in (("A",spec["base"]),("B",spec["candidate"])):
            build(ref,args.artifacts.resolve()/arm,args.go)
    else:
        collect(args.model,args.snapshot.resolve(),args.artifacts.resolve(),args.output.resolve())
