#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Rebuild and measure the last real 32-token tile from frozen 4,064-token KV."""
import argparse
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRIOR = HERE.parent / "m4-qwen-kv7-20261204"
sys.path.insert(0, str(PRIOR))
import bench as prior
sys.path.insert(0, str(ROOT / "scripts"))
from context_sweep_timing import instrument_context_sweep

BASE = "b7a342468cd73e9443ccdebdf539d2708a0d4ecb"
ORDERS = ("AB", "BA", "AA", "BA", "AB", "BB")
probe = prior.probe
require = prior.require


def fixture(package, mode):
    text = (PRIOR / "resident_test.go.txt").read_text()
    old = "req.Prefix != 128 && req.Prefix != 1024 && req.Prefix != 4096"
    switch = 'case "prepare":'
    require(text.count(old) == 1 and text.count(switch) == 1, "prior fixture changed")
    text = text.replace(old, "req.Prefix != tilePrefix").replace(switch,
        'case "tile", "diagnostic":\n\t\t\treply(runTile(t, &r, req.Op == "diagnostic"))\n\t\t'+switch)
    (package / "tile_resident_test.go").write_text(text)
    shutil.copyfile(HERE / "tile_test.go.txt", package / "tile_test.go")
    if mode == "stage":
        instrument_context_sweep(package / "monolith.go")
        timers = ROOT / "testdata/probes/context_sweep_timing.go"
        (package / "tile_timing_test.go").write_text(timers.read_text() + """
func init() {
    tileStageContext = func(ctx context.Context) (context.Context, any) {
        timing := new(contextSweepTiming)
        return context.WithValue(ctx, contextSweepTimingKey{}, timing), timing
    }
}
""")


def build(rev, arm, out, go):
    require(re.fullmatch(r"[0-9a-f]{40}", rev) and ((arm == "A") == (rev == BASE)), "unexpected revision")
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == prior.VERSION, "wrong toolchain")
    archive = subprocess.check_output(["git", "archive", rev, "--", "cmd/monolith", "go.mod", "go.sum"], cwd=ROOT)
    dest = out / arm
    dest.mkdir(parents=True)
    record = dict(revision=rev, go=prior.VERSION, binaries={}, compiled={})
    for mode in (("stage", "ordinary") if arm == "A" else ("ordinary",)):
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            src = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                for member in tar:
                    if member.isfile():
                        path = src / member.name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(tar.extractfile(member).read())
            record["sources"] = {k:v for k,v in prior.all_digests(src).items() if
                k in ("go.mod","go.sum") or (k.endswith((".s",".go")) and not k.endswith("_test.go"))}
            fixture(src / "cmd/monolith", mode)
            record["compiled"][mode] = hashlib.sha256(json.dumps(prior.all_digests(src), sort_keys=True).encode()).hexdigest()
            exe = dest / mode
            subprocess.run([go,"test","-c","-trimpath","-buildvcs=false","-o",exe,"./cmd/monolith"], cwd=src,env=env,check=True)
            record["binaries"][mode] = probe.sha(exe)
    prior.save(out / (arm+".json"), record)


def inputs():
    files = [HERE/"tile.py", HERE/"tile_test.go.txt", PRIOR/"bench.py", PRIOR/"resident_test.go.txt",
             ROOT/"scripts/context_sweep_timing.py", ROOT/"testdata/probes/context_sweep_timing.go",
             prior.CORPUS, HERE.parent/"m4-sampling-cutoff-20261203/http-protocol.json",
             Path(sys.modules["measure"].__file__),Path(probe.__file__),Path(sys.modules[probe.Worker.__module__].__file__)]
    return {str(p.relative_to(ROOT)):probe.sha(p) for p in files}


def schedule(phase):
    if phase == "diagnosis":
        yield "prepare", "A", 1, -1, 0
        yield "warm", "A", 1, -1, 0
        for i in range(4):
            yield "diagnostic", "A", 1, i, 0
        return
    for sessions in (1, 2):
        for arm in "AB":
            yield "prepare", arm, sessions, -1, 0
            yield "warm", arm, sessions, -1, 0
        for i, order in enumerate(ORDERS):
            for j, arm in enumerate(order):
                yield "timed", arm, sessions, i, j


def collect(snapshot, builds, out, phase):
    require((platform.system(),platform.machine(),probe.command("/usr/sbin/sysctl","-n","machdep.cpu.brand_string"))
            == ("Darwin","arm64","Apple M4"), "requires Apple M4")
    arms = "A" if phase == "diagnosis" else "AB"
    mode = "stage" if phase == "diagnosis" else "ordinary"
    out.mkdir(parents=True,exist_ok=True)
    with (out/(phase+".jsonl")).open("x",buffering=1) as journal, ExitStack() as clean:
        def emit(event, **fields):
            print(json.dumps(dict(event=event,time_ns=time.monotonic_ns(),memory=probe.memory(),**fields),separators=(",",":")),file=journal)
        mans={a:json.loads((builds/(a+".json")).read_bytes()) for a in arms}
        require(mans["A"]["revision"] == BASE,"wrong baseline")
        emit("start",phase=phase,cpu="Apple M4",go=prior.VERSION,inputs=inputs(),files=prior.MODEL["files"],
             manifests={a:probe.sha(builds/(a+".json")) for a in arms})
        folder=Path(clean.enter_context(tempfile.TemporaryDirectory(dir=out)))
        prior.stage(snapshot,folder,prior.MODEL["files"])
        env=dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=str(folder),MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS))
        workers={}
        for a in arms:
            exe=builds/a/mode
            require(probe.sha(exe)==mans[a]["binaries"][mode] and mans[a]["go"]==prior.VERSION,"binary changed")
            err=clean.enter_context((out/f"{phase}-{a}.log").open("xb"))
            w=prior.Resident(exe,env,err); workers[a]=w; clean.callback(w.stop)
            ready=w.receive(240); require(ready["pid"]==w.proc.pid,"pid mismatch"); emit("ready",arm=a,reply=ready)
        for event,arm,sessions,i,j in schedule(phase):
            w=workers[arm]
            op="prepare" if event=="prepare" else ("diagnostic" if phase=="diagnosis" else "tile")
            args={"sessions":sessions,"prefix":4064} if op=="prepare" else {}
            result=w.request(op,**args)
            emit(event,arm=arm,sessions=sessions,pair=i,slot=j,reply=result)
            print(phase,event,arm,sessions,i,j,flush=True)
        for a,w in workers.items():
            reply=w.request("quit"); code=w.proc.wait(30)
            emit("exit",arm=a,reply=reply,code=code);require(code==0 and reply=={"stopped":True},"unclean exit")
        emit("complete")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    b=sub.add_parser("build");b.add_argument("revision");b.add_argument("arm",choices=("A","B"));b.add_argument("builds",type=Path);b.add_argument("--go",default="go")
    r=sub.add_parser("run");r.add_argument("phase",choices=("diagnosis","pairs"));r.add_argument("snapshot",type=Path);r.add_argument("builds",type=Path);r.add_argument("out",type=Path)
    a=parser.parse_args()
    if a.action=="build":
        build(a.revision,a.arm,a.builds.resolve(),a.go)
    else:
        collect(a.snapshot.resolve(),a.builds.resolve(),a.out.resolve(),a.phase)
