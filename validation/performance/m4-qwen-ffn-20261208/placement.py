#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Toggle only SwiGLU placement inside one resident with canonical Qwen KV."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import time

from phase import HERE, TARGET, fixed, prior, probe, replace, require

ORDERS = ("OW", "WO", "OO", "WO", "OW", "WW", "OW", "WO",
          "WO", "OW", "WW", "OW", "WO", "OO", "WO", "OW")
OPS = {"O": "owner-swiglu", "W": "worker-swiglu"}


def overlay(src):
    path = src / TARGET
    s = path.read_text()
    anchor = "func (w *decodeWorkspace) projectQwenGateUpRange"
    s = replace(s, anchor, "var workerSwiGLU bool\n\n" + anchor)
    call = "\tswiGLUInPlace(w.G[start:end], w.U[start:end])"
    s = replace(s, call, "\tif workerSwiGLU {\n\t"+call+"\n\t}")
    anchor = "\n\t\tif compactFFNBatch {\n\t\t\tlinearDecodeFFN(executor, w.Q, w.G, b.Down"
    s = replace(s, anchor, "\n\t\tif groupGateUp && !workerSwiGLU { swiGLUInPlace(w.G, w.U) }"+anchor)
    path.write_text(s)
    harness = src / "cmd/monolith/fixed_resident_test.go"
    s = harness.read_text()
    anchor = 'case "isolated","post","control-tile":'
    s = replace(s, anchor, '''case "owner-swiglu","worker-swiglu":
            workerSwiGLU = req.Op == "worker-swiglu"
            reply(state.sample(t,&r,"isolated"))
        ''' + anchor)
    harness.write_text(s)
    return {name: probe.sha(src / name) for name in (TARGET, str(harness.relative_to(src)))}


def collect(snapshot, canonical, out):
    rev = json.loads((HERE / "candidate.json").read_bytes())["candidate"]
    env = probe.isolated_go_environment()
    require(probe.command("go", "version", env=env) == prior.VERSION, "wrong Go toolchain")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4",
            "requires Apple M4")
    out.mkdir()
    binary = out / "resident"
    with fixed.staged_sources(rev) as (src, record):
        record["overlay"] = overlay(src)
        subprocess.run(["go", "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                       cwd=src, env=env, check=True)
    name, _, _, endpoint, signature, _, digest = next(fixed.cells())
    require(probe.sha(canonical / "1-1024.bin") == digest, "wrong canonical KV")
    record.update(binary=probe.sha(binary), driver=probe.sha(Path(__file__)),
                  initial_memory=probe.memory(), canonical=digest, orders=list(ORDERS), model=prior.MODEL["files"])
    with ExitStack() as cleanup:
        staged = Path(cleanup.enter_context(TemporaryDirectory(dir=out)))
        prior.stage(snapshot, staged, prior.MODEL["files"])
        env.update(MONOLITH_RESIDENT_MODEL=str(staged), MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),
                   MONOLITH_FIXED_SNAPSHOTS=str(canonical))
        log = cleanup.enter_context((out / "resident.log").open("xb"))
        child = prior.Resident(binary, env, log)
        cleanup.callback(child.stop)
        ready = child.receive(240)
        fixed.check_ready(ready, set())
        record["ready"] = ready
        prior.save(out / "build.json", record)
        require(child.request("load", sessions=1, prefix=1024, ids=signature["ids"])
                 == dict(endpoint=endpoint, file_sha256=digest), "wrong initial KV")
        with (out / "placement.jsonl").open("x", buffering=1) as journal:
            for pair, order in enumerate(("OW",) + ORDERS):
                for position, arm in enumerate(order):
                    reply = child.request(OPS[arm])
                    row = dict(cell=name, pair=pair, position=position, arm=arm, reply=reply,
                               memory=probe.memory(), time_ns=time.monotonic_ns())
                    print(json.dumps(row, separators=(",", ":")), file=journal)
                    fixed.check_memory(row["memory"], record["initial_memory"])
                    fixed.check_sample(reply, signature)
        require(child.request("verify") == endpoint, "canonical parent changed")
        require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "unclean exit")
    prior.save(out / "end.json", dict(endpoint=endpoint, code=0, memory=probe.memory()))
    prior.save(out / "result.json", score(out))


def score(out):
    path = out / "placement.jsonl"
    rows = iter(map(json.loads, path.read_bytes().splitlines()))
    record = json.loads((out / "build.json").read_bytes())
    end = json.loads((out / "end.json").read_bytes())
    name, _, _, endpoint, signature, _, digest = next(fixed.cells())
    require(record["canonical"] == digest and record["driver"] == probe.sha(Path(__file__))
            and record["orders"] == list(ORDERS) and record["model"] == prior.MODEL["files"]
            and record["revision"] == json.loads((HERE / "candidate.json").read_bytes())["candidate"]
            and end["endpoint"] == endpoint and end["code"] == 0, "wrong placement provenance")
    fixed.check_memory(end["memory"], record["initial_memory"])
    fixed.check_ready(record["ready"], set())
    ratios = {"OW": [], "WO": [], "OO": [], "WW": []}
    clock = 0
    for pair, order in enumerate(("OW",) + ORDERS):
        samples = []
        for position, arm in enumerate(order):
            row = next(rows, None)
            require(row and (row["cell"], row["arm"], row["pair"], row["position"]) == (name, arm, pair, position)
                    and row["time_ns"] > clock, "wrong placement order")
            clock = row["time_ns"]
            fixed.check_memory(row["memory"], record["initial_memory"])
            samples.append(sum(fixed.check_sample(row["reply"], signature)))
        if pair:
            first, second = samples
            ratios[order].append(Fraction(first, second) if order == "WO" else Fraction(second, first))
    require(next(rows, None) is None, "extra samples")
    mixed = ratios["OW"] + ratios["WO"]
    return dict(exact=True, median_ratio=str(median(mixed)), wins=sum(v < 1 for v in mixed),
                ratios={key: [str(v) for v in values] for key, values in ratios.items()},
                median_by_order={key: str(median(values)) for key, values in ratios.items()},
                journal_sha256=probe.sha(path))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    live = modes.add_parser("run")
    for k in ("snapshot", "canonical", "out"):
        live.add_argument(k, type=Path)
    modes.add_parser("score").add_argument("out", type=Path)
    args = cli.parse_args()
    if args.action == "run":
        collect(args.snapshot.resolve(), args.canonical.resolve(), args.out.resolve())
    else:
        print(json.dumps(score(args.out.resolve()), indent=2))
