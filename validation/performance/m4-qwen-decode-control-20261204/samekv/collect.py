#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build ordinary package probes and replay canonical FP16 KV on real M4."""
import argparse
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent.parent / "m4-qwen-kv7-20261204"
ROOT = HERE.parents[3]
sys.path.insert(0, str(PRIOR))
import bench as prior

P = json.loads((HERE / "protocol.json").read_bytes())
BASE = P["control_revision"]
CANDIDATE = "9498acfc12d16a324aae09cf22f1beaf2fb4bd8f"
probe, require = prior.probe, prior.require


def inputs():
    deps = [Path(__file__), HERE/"fixture.go.txt", HERE/"protocol.json", PRIOR/"bench.py",
            PRIOR/"resident_test.go.txt", PRIOR/"ordinary.jsonl", prior.CORPUS,
            PRIOR/"protocol.json", PRIOR.parent/"m4-sampling-cutoff-20261203/http-protocol.json",
            Path(sys.modules["measure"].__file__), Path(probe.__file__),
            Path(sys.modules[probe.Worker.__module__].__file__),
            ROOT/"scripts/compare_inference.py", ROOT/"scripts/quant_quality.py"]
    return {str(f.relative_to(ROOT)): probe.sha(f) for f in deps}


def fixture(package, arm):
    src = (PRIOR/"resident_test.go.txt").read_text()
    for old, new in [
        ("Sessions, Prefix int", "Sessions, Prefix int\n IDs [][]int"),
        ("defer r.closeCaches()", "defer r.closeCaches()\n var state fixedState"),
        ('case "prepare":', '''case "export":
            reply(exportFixed(t,&r,req))
        case "load":
            reply(state.load(t,&r,req))
        case "verify":
            reply(fixedEndpoint(&r))
        case "isolated","post","control-tile":
            reply(state.sample(t,&r,req.Op))
        case "prepare":'''),
    ]:
        require(src.count(old) == 1, "fixture anchor changed")
        src = src.replace(old, new)
    (package/"fixed_resident_test.go").write_text(src)
    # Match the scheduler's outer fast-path check as well as the new helper.
    # The final chunk of a 1,024-token prefill starts at position 992.
    invoke = "return m.prefillSelected(ctx,caches,chunks,e,w,nil)"
    if arm == "C":
        invoke = """if len(chunks[0]) > 1 && caches[0].Pos >= 1024 {
            return m.prefillPrompt(ctx,caches,chunks,e,w,nil)
        }
        """ + invoke
    src = (HERE/"fixture.go.txt").read_text() + """
func (m *Model) fixedProductionPrompt(ctx context.Context, caches []*KVCache, chunks [][]int, e *kernelExecutor, w *decodeWorkspace) ([]float32, error) {
    INVOKE
}
""".replace("INVOKE", invoke)
    (package/"fixed_comparison_test.go").write_text(src)


def build(arm, out):
    rev = BASE if arm == "A" else CANDIDATE
    dest = out/arm
    dest.mkdir(parents=True)
    env = probe.isolated_go_environment()
    require(probe.command("go", "version", env=env) == prior.VERSION, "wrong Go")
    data = subprocess.check_output(["git","archive",rev,"--","cmd/monolith","go.mod","go.sum"],cwd=ROOT)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        src = Path(temp)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for member in tar:
                if member.isfile():
                    path = src/member.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(tar.extractfile(member).read())
        source = {n:h for n,h in prior.all_digests(src).items() if n in ("go.mod","go.sum") or
                  n.endswith((".go",".s")) and not n.endswith("_test.go")}
        fixture(src/"cmd/monolith",arm)
        compiled = hashlib.sha256(json.dumps(prior.all_digests(src),sort_keys=True).encode()).hexdigest()
        binary = dest/"resident"
        subprocess.run(["go","test","-c","-trimpath","-buildvcs=false","-o",binary,"./cmd/monolith"],cwd=src,env=env,check=True)
    prior.save(out/(arm+".json"),dict(revision=rev,go=prior.VERSION,sources=source,
                                      compiled_sha256=compiled,binary_sha256=probe.sha(binary)))


def anchor(n, length):
    prep = sig = None
    for line in (PRIOR/"ordinary.jsonl").read_bytes().splitlines():
        row = json.loads(line)
        if (row.get("arm"),row.get("sessions"),row.get("prefix")) != ("A",n,length):
            continue
        if row["event"] == "prepare":
            prep = row["reply"]
        if row["event"] == "timed":
            sig = row["reply"]["signature"]
            break
    require(prep and sig, "missing archived greedy trajectory")
    endpoint = dict(kv_sha256=prep["kv_sha256"],positions=[length]*n,kv_bytes=n*length*24*128*4,
                    first_logits_sha256=sig["logits"][0],ids=sig["ids"][0])
    return endpoint, sig, prep["prompt_sha256"]


def schedule(n, length):
    for arm in "AC":
        yield "load",arm,"load",-1,-1
        for mode in ("isolated","post"):
            yield "warm",arm,mode,-1,-1
    for i,order in enumerate(P["orders"]):
        modes = ("isolated","post") if i%2==0 else ("post","isolated")
        for mode in modes:
            for j,arm in enumerate(order):
                yield "timed",arm,mode,i,j
    if length == 4096:
        for mode in ("control-tile","post"):
            yield "within-warm","C",mode,-1,-1
        for i,order in enumerate(P["within_orders"]):
            for j,variant in enumerate(order):
                mode = "control-tile" if variant=="R" else "post"
                yield "within","C",mode,i,j
    for arm in "AC":
        yield "verify",arm,"verify",-1,-1


def collect(model, builds, out):
    require((platform.system(),platform.machine(),probe.command("/usr/sbin/sysctl","-n","machdep.cpu.brand_string"))
            == ("Darwin","arm64","Apple M4"),"requires Apple M4")
    out.mkdir(parents=True,exist_ok=True)
    with (out/"samekv.jsonl").open("x",buffering=1) as f, ExitStack() as all_workers:
        def emit(event,**fields):
            mem=probe.memory()
            print(json.dumps(dict(event=event,clock=time.monotonic_ns(),memory=mem,**fields),
                             separators=(",",":"),allow_nan=False),file=f)
            require(mem["free_percent"]>=30 and mem["swapouts"]==initial["swapouts"],"memory guard failed")
        initial=probe.memory()
        emit("start",inputs=inputs(),manifests={a:probe.sha(builds/(a+".json")) for a in "AC"},
             initial=initial,go=prior.VERSION,cpu="Apple M4",model=prior.MODEL["files"])
        data = Path(all_workers.enter_context(tempfile.TemporaryDirectory(dir=out)))
        prior.stage(model,data,prior.MODEL["files"])
        snapshots=out/"snapshots"
        snapshots.mkdir()
        env=dict(probe.isolated_go_environment(),MONOLITH_RESIDENT_MODEL=str(data),
                 MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),MONOLITH_FIXED_SNAPSHOTS=str(snapshots))
        def launch(label,arm,stack):
            exe=builds/arm/"resident"
            record=json.loads((builds/(arm+".json")).read_bytes())
            require(record["revision"]==(BASE if arm=="A" else CANDIDATE) and record["go"]==prior.VERSION and
                    probe.sha(exe)==record["binary_sha256"], "wrong measured binary")
            err=stack.enter_context((out/(label+".log")).open("xb"))
            worker=prior.Resident(exe,env,err)
            stack.callback(worker.stop)
            reply=worker.receive(240)
            require(reply["pid"]==worker.proc.pid, "resident PID mismatch")
            emit("ready",resident=label,arm=arm,reply=reply)
            return worker

        def finish(label,w):
            reply=w.request("quit")
            code=w.proc.wait(30)
            emit("exit",resident=label,reply=reply,code=code)
            require(reply=={"stopped":True} and code==0,"unclean exit")

        # Make the four canonical artifacts once, incrementally extending each
        # session's immutable, page-aligned prefix in the unmodified release.
        with ExitStack() as prepare:
            builder=launch("builder","A",prepare)
            for n in P["sessions"]:
                for length in P["prefixes"]:
                    # Export includes actual prefill, up to several minutes.
                    data=json.dumps(dict(op="export",sessions=n,prefix=length)).encode()+b"\n"
                    builder.proc.stdin.write(data)
                    builder.proc.stdin.flush()
                    reply=builder.receive(1800)
                    artifact=snapshots/f"{n}-{length}.bin"
                    require(reply["file_sha256"]==probe.sha(artifact) and reply["endpoint"]==anchor(n,length)[0],
                            "canonical builder mismatch")
                    emit("export",sessions=n,prefix=length,reply=reply)
                    print("exported",length,n,flush=True)
            finish("builder",builder)
        residents={a:launch(a,a,all_workers) for a in "AC"}
        for n in P["sessions"]:
            for length in P["prefixes"]:
                endpoint,sig,_=anchor(n,length)
                for event,arm,mode,pair,slot in schedule(n,length):
                    fields={}
                    if event=="load":
                        fields=dict(sessions=n,prefix=length,ids=sig["ids"])
                    reply=residents[arm].request(mode,**fields)
                    emit(event,arm=arm,mode=mode,sessions=n,prefix=length,pair=pair,slot=slot,reply=reply)
                    if event not in ("verify","load"):
                        require(reply["signature"]==sig,"canonical decode signature mismatch")
                        if mode!="isolated":
                            require(reply["tile_endpoint"]==endpoint,"conditioning tile endpoint mismatch")
                print("complete cell",length,n,flush=True)
        for arm,w in residents.items():
            finish(arm,w)
        emit("complete")


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    b=sub.add_parser("build")
    b.add_argument("arm",choices=("A","C")); b.add_argument("builds",type=Path)
    r=sub.add_parser("run")
    for arg in ("model","builds","out"):
        r.add_argument(arg,type=Path)
    args=p.parse_args()
    if args.command=="build":
        build(args.arm,args.builds.resolve())
    else:
        collect(args.model.resolve(),args.builds.resolve(),args.out.resolve())
