#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare the two historical prefill bodies within one process and one worker pool."""
import argparse
from fractions import Fraction
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "m4-qwen-prefill-20261204"))
import http_collect as old

PLAN = json.loads((HERE / "historical-plan.json").read_bytes())
require = old.require


def digest(data):
    return sha256(data).hexdigest()


def source_plan():
    return {name: old.probe.sha(HERE / name)
            for name in ("historical.py", "historical-plan.json", "historical_test.go.txt")}


def split_body(source):
    first = source.index(b"func (m *Model) prefillSelected(")
    end = source.index(b"\nfunc ", first)
    return source[:first], source[first:end], source[end:]


def build(out):
    out.mkdir(parents=True)
    env = old.probe.isolated_go_environment()
    require(old.probe.command("go", "version", env=env) == old.SPEC["go"], "unexpected Go version")
    path = "cmd/monolith/monolith.go"
    source = {arm: subprocess.check_output(["git", "show", PLAN[arm]+":"+path], cwd=ROOT)
              for arm in "AB"}
    a_pre, a, a_post = split_body(source["A"])
    b_pre, b, b_post = split_body(source["B"])
    require((a_pre, a_post) == (b_pre, b_post) and a != b, "unaccounted source difference")
    archive = subprocess.check_output(["git", "archive", PLAN["A"], "--", "cmd/monolith", "go.mod", "go.sum"], cwd=ROOT)
    with tempfile.TemporaryDirectory(dir=out) as folder, tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        src = Path(folder)
        for member in tar:
            if member.isfile() and not member.name.endswith("_test.go"):
                target = src / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(member).read())
        pkg = src / "cmd/monolith"
        overlay = b'package main\nimport ("context"; "errors"; "math"; "runtime"; "runtime/trace")\n'
        overlay += b.replace(b"func (m *Model) prefillSelected(", b"func (m *Model) historicalShortB(", 1)
        (pkg/"oldb_test.go").write_bytes(overlay)
        (pkg/"ablation_test.go").write_bytes((HERE/"historical_test.go.txt").read_bytes())
        files = {str(p.relative_to(src)):old.probe.sha(p) for p in sorted(src.rglob("*")) if p.is_file()}
        subprocess.run(["go","test","-c","-trimpath","-buildvcs=false","-o",out/"resident","./cmd/monolith"],
                       env=env,cwd=src,check=True)
    old.write_new(out/"build.json",dict(revisions={a:PLAN[a] for a in "AB"}, binary=old.probe.sha(out/"resident"),
                 inputs=source_plan(),compiled=files,body_sha256={"A":digest(a),"B":digest(b)}))


def run(snapshot, build_dir, out):
    record=json.loads((build_dir/"build.json").read_bytes())
    require(record["inputs"] == source_plan() and record["binary"] == old.probe.sha(build_dir/"resident"),"changed build")
    require((platform.system(),platform.machine(),old.probe.command("/usr/sbin/sysctl","-n","machdep.cpu.brand_string"))
            == ("Darwin","arm64","Apple M4"),"unexpected host")
    out.mkdir(parents=True,exist_ok=True)
    old.write_new(out/"build.json",record)
    with tempfile.TemporaryDirectory(dir=out) as staged, (out/"historical.jsonl").open("x",buffering=1) as journal:
        old.stage(snapshot,Path(staged),old.MODEL["files"])
        env=dict(old.probe.isolated_go_environment(), QWEN_SNAPSHOT=staged,QWEN_ABLATION_ORDERS=" ".join(PLAN["orders"]))
        def emit(**fields):
            print(json.dumps(dict(time_ns=time.monotonic_ns(),memory=old.probe.memory(),**fields)),file=journal)
        emit(event="start",build=old.probe.sha(out/"build.json"),model=old.MODEL["revision"],files=old.MODEL["files"])
        with (out/"stderr.log").open("xb") as err, subprocess.Popen([build_dir/"resident","-test.timeout=40m",
                "-test.run=^TestHistoricalShortPrefill$"],stdout=subprocess.PIPE,stderr=err,env=env) as proc:
            for line in proc.stdout:
                if line.rstrip() == b"PASS":
                    continue
                row=json.loads(line)
                require(row["pid"]==proc.pid,"resident changed")
                emit(event="sample",**row)
                print(row["pair"],row["slot"],row["arm"],flush=True)
            code=proc.wait()
            emit(event="exit",code=code,pid=proc.pid)
            require(code==0,"historical resident failed")


def score(out):
    rows=[json.loads(s) for s in (out/"historical.jsonl").read_bytes().splitlines()]
    build_record=json.loads((out/"build.json").read_bytes())
    require(build_record["revisions"]=={a:PLAN[a] for a in "AB"} and
            build_record["inputs"]==source_plan(),"unexpected historical inputs")
    release = json.loads((HERE.parent/"m4-qwen-prefill-20261204/http-freeze.json").read_bytes())["arms"]
    require(build_record["body_sha256"]=={"A":"7ff87fb0494911bc3174619f06546fea04858a94d575764ffe42e925fd981323",
                                         "B":"5a206d923d22f3510e56b0b33cd29c4d8e23d6b0f38c1191a514145200e0955b"},
            "unexpected historical forward body")
    compiled=build_record["compiled"]
    fixture_files={"cmd/monolith/oldb_test.go","cmd/monolith/ablation_test.go"}
    require(set(compiled)==set(release["A"]["sources"])|fixture_files and
            all(compiled[n]==h for n,h in release["A"]["sources"].items()) and
            compiled["cmd/monolith/ablation_test.go"]==old.probe.sha(HERE/"historical_test.go.txt"),"unexpected compiled files")
    require(rows[0]["event"]=="start" and rows[0]["files"]==old.MODEL["files"] and
            rows[0]["model"]==old.MODEL["revision"] and rows[0]["build"]==old.probe.sha(out/"build.json") and
            rows[-1]["event"]=="exit" and rows[-1]["code"]==0 and
            len(rows)==2+2*len(PLAN["orders"]),"incomplete collection")
    require(all(x["time_ns"]<y["time_ns"] for x,y in zip(rows,rows[1:])),"nonmonotonic journal")
    min_free=min(r["memory"]["free_percent"] for r in rows)
    base_swaps=rows[0]["memory"]["swapouts"]
    require(min_free>=30 and all(r["memory"]["swapouts"]==base_swaps for r in rows),"memory guard failed")
    ratios,noise,all_times=[],[],[]
    scores=rows[1:-1]
    signatures=set()
    for i,order in enumerate(PLAN["orders"]):
        durations=[]
        for slot,arm in enumerate(order):
            r=scores[2*i+slot]
            require(r["event"]=="sample" and (r["pair"],r["slot"],r["arm"])==(i,slot,arm) and
                    r["pid"]==rows[-1]["pid"] and r["id"]==16002,"order or endpoint changed")
            spans=r["chunks_ns"]
            require(len(spans)==32 and all(type(t) is int and t>0 for t in spans),"invalid sample")
            signatures.add((r["logits_sha256"],r["kv_sha256"]))
            durations.append(sum(spans))
        if i<PLAN["warm_pairs"]:
            continue
        fraction=Fraction(durations[1],durations[0])
        all_times.append(dict(order=order,seconds=[ns/1e9 for ns in durations]))
        if len(set(order))==1:
            noise.append(abs(fraction-1))
        else:
            ratios.append(fraction if order=="AB" else 1/fraction)
    require(len(signatures)==1 and all(len(h)==64 for h in next(iter(signatures))),"signature mismatch")
    center=median(ratios)
    penalty=center>Fraction(105,100) and sum(v>1 for v in ratios)>=3 and center-1>median(noise)
    return dict(stable_body_penalty=penalty,median_ratio=float(center),b_slower=sum(v>1 for v in ratios),
                mixed_ratios=list(map(str,ratios)),same_arm_median_absolute_change=float(median(noise)),
                ordered=all_times,min_free_percent=min_free,new_swapouts=0,signatures=list(next(iter(signatures))),
                journal_sha256=old.probe.sha(out/"historical.jsonl"))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    subs=p.add_subparsers(dest="action",required=True)
    subs.add_parser("build").add_argument("out",type=Path)
    r=subs.add_parser("run")
    for key in ("snapshot","builds","out"):
        r.add_argument(key,type=Path)
    subs.add_parser("score").add_argument("out",type=Path)
    a=p.parse_args()
    if a.action=="build":
        build(a.out.resolve())
    elif a.action=="run":
        run(a.snapshot.resolve(),a.builds.resolve(),a.out.resolve())
    else:
        print(json.dumps(score(a.out),indent=2))
