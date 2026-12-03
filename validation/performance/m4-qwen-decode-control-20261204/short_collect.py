#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Collect isolated single-session timings using the archived 1,024-token HTTP workload."""
import argparse
from contextlib import ExitStack
from decimal import Decimal
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time

HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / "short-protocol.json"
SPEC = json.loads(PROTOCOL.read_bytes())
PRIOR = (HERE / SPEC["old_study"]).resolve()
sys.path.insert(0, str(PRIOR))
import http_collect as http

NAMES = ("queue_wait", "first_token", "batch_compute")


def counters(port):
    doc = http.request(port, "/metrics")[0]
    fields = dict(line.split() for line in doc.splitlines() if len(line.split()) == 2 and not line.startswith("#"))
    result = {}
    for name in NAMES:
        prefix = "monolith_" + name + "_seconds"
        result[name] = [int(fields[prefix + "_count"]), int(Decimal(fields[prefix + "_sum"]) * 10**9)]
    for key, value in fields.items():
        if key.startswith("short_probe_"):
            result[key] = int(value)
    return result


def run(phase, snapshot, builds, out):
    out.mkdir(parents=True, exist_ok=True)
    http.require((platform.system(), platform.machine(), http.probe.command("/usr/sbin/sysctl","-n","machdep.cpu.brand_string"))
                 == ("Darwin", "arm64", "Apple M4"), "requires Apple M4")
    freeze = json.loads((PRIOR/"http-freeze.json").read_bytes())
    if phase == "ordinary":
        http.require(http.prepare_freeze(builds) == freeze, "ordinary binary or model identity mismatch")
        binaries = {a:freeze["arms"][a]["sha256"] for a in "AB"}
    else:
        binaries = json.loads((builds/"diagnostic-builds.json").read_bytes())
        for a in "AB":
            http.require(binaries[a]["source_revision"] == freeze["arms"][a]["revision"] and
                         binaries[a]["sha256"] == http.probe.sha(builds/a/"monolith"), "changed diagnostic binary")

    with (out / (phase+".jsonl")).open("x", buffering=1) as log, TemporaryDirectory(dir=out) as tmp:
        initial = http.probe.memory()
        def emit(event, **fields):
            r = dict(event=event, time_ns=time.monotonic_ns(), memory=http.probe.memory(), **fields)
            print(json.dumps(r,separators=(",", ":")), file=log)
            http.require(r["memory"]["free_percent"] >= 30 and r["memory"]["swapouts"] == initial["swapouts"],
                         "memory guard failed")
        emit("start", phase=phase, initial=initial, collector=http.probe.sha(Path(__file__)),
             protocol=http.probe.sha(PROTOCOL), freeze=http.probe.sha(PRIOR/"http-freeze.json"), binaries=binaries)
        http.stage(snapshot, Path(tmp), freeze["model_files"])
        for wave, sequence in enumerate(SPEC["orders"][phase]):
            order = SPEC["start_orders"][wave]
            with ExitStack() as stack:
                live = {}
                for arm in order:
                    proc, port, state = http.server(stack, out, phase+arm, builds/arm/"monolith", tmp, wave)
                    live[arm] = proc,port
                    emit("ready", wave=wave, arm=arm, pid=proc.pid, health=state)
                def invoke(arm, n, pair, slot):
                    proc,port = live[arm]
                    before = http.health(port)
                    metrics0 = counters(port)
                    reply = http.post(port,n,0,Barrier(1))
                    metrics1 = counters(port)
                    after = http.health(port)
                    emit("warm" if n==8 else "timed",wave=wave,pair=pair,slot=slot,arm=arm,length=n,pid=proc.pid,
                         before=before,after=after,metrics0=metrics0,metrics1=metrics1,response=reply)
                    http.check_group(before,after,[reply],n,1)
                    print(phase,wave,pair,slot,arm,n,flush=True)
                for slot,arm in enumerate(order):
                    invoke(arm,8,-1,slot)
                for pair,arms in enumerate(sequence):
                    for slot,arm in enumerate(arms):
                        invoke(arm,1024,pair,slot)
                for arm in order:
                    proc,port=live[arm]
                    emit("stopped",wave=wave,arm=arm,pid=proc.pid,health=http.health(port),code=http.stop(proc))
        emit("complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase",choices=SPEC["orders"])
    for arg in ("snapshot","builds","out"):
        parser.add_argument(arg,type=Path)
    args = parser.parse_args()
    run(args.phase,args.snapshot.resolve(),args.builds.resolve(),args.out.resolve())
