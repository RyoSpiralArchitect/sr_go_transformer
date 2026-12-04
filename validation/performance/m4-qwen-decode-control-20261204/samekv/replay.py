#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Recompute the fixed-input decision from the signed, ordered M4 samples."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
from statistics import median

import collect

P, require = collect.P, collect.require


def describe(pairs, orders, candidate, control, metric, limit=None, wins_required=0):
    values={a:[] for a in (control,candidate)}
    ratios,noise=[],[]
    for i,order in enumerate(orders):
        x,y=(metric(v) for v in pairs[i])
        if order[0]==order[1]:
            noise.append(abs(Fraction(y,x)-1))
            continue
        obs=dict(zip(order,(x,y)))
        for arm in values:
            values[arm].append(obs[arm])
        ratios.append(Fraction(obs[candidate],obs[control]))
    middle=median(ratios)
    wins=sum(r<1 for r in ratios)
    result=dict(ratios=[str(r) for r in ratios],median_ratio=str(middle),wins=wins,
                same_arm_abs_changes=[float(n) for n in noise],
                median_ms={a:median(ns)/1e6 for a,ns in values.items()})
    if limit is not None:
        result["passed"]=middle<=limit and wins>=wins_required
    return result


def score(archive):
    sha=collect.probe.sha
    files={a:archive/(a+".json") for a in "AC"}
    manifests={a:json.loads(p.read_bytes()) for a,p in files.items()}
    for a,m in manifests.items():
        require(m["revision"]==(collect.BASE if a=="A" else collect.CANDIDATE) and m["go"]==collect.prior.VERSION and
                {"cmd/monolith/monolith.go","go.mod","go.sum"}<=m["sources"].keys() and
                all(re.fullmatch("[0-9a-f]{64}",v) for v in
                    [m["binary_sha256"],m["compiled_sha256"],*m["sources"].values()]),"wrong build")
    require(manifests["A"]["binary_sha256"]!=manifests["C"]["binary_sha256"] and
            manifests["A"]["sources"]!=manifests["C"]["sources"],"identical binary arms")
    rows=iter(map(json.loads,(archive/"samekv.jsonl").read_bytes().splitlines()))
    last=-1
    mem=[]
    def take(event,**fields):
        nonlocal last
        r=next(rows,None)
        require(r and r["event"]==event and all(r.get(k)==v for k,v in fields.items()) and
                type(r["clock"]) is int and r["clock"]>last,"invalid schedule or time for "+event)
        last=r["clock"]; mem.append(r["memory"])
        return r

    start=take("start",cpu="Apple M4",go=collect.prior.VERSION,inputs=collect.inputs(),
               model=collect.prior.MODEL["files"],manifests={a:sha(f) for a,f in files.items()})
    pids=set()
    def ready(label,a):
        r=take("ready",resident=label,arm=a)["reply"]
        require(r["ready"] is True and r["instrumented"] is False and r["workers"]==4 and
                r["format"]=="f16" and r["shape"]==[24,896,14,2,64] and type(r["pid"]) is int and
                r["pid"]>0 and r["pid"] not in pids,"wrong or reused resident")
        pids.add(r["pid"])
    def stop(label):
        take("exit",resident=label,reply={"stopped":True},code=0)
    ready("builder","A")
    artifact={}
    for n in P["sessions"]:
        for length in P["prefixes"]:
            r=take("export",sessions=n,prefix=length)["reply"]
            endpoint,_,prompt=collect.anchor(n,length)
            require(r["prepare"]["prompt_sha256"]==prompt and r["endpoint"]==endpoint and
                    re.fullmatch("[0-9a-f]{64}",r["file_sha256"]),"canonical input mismatch")
            artifact[n,length]=r["file_sha256"]
    stop("builder")
    for a in "AC":
        ready(a,a)
    cells={}
    within={}
    all_pass=True
    for n in P["sessions"]:
        for length in P["prefixes"]:
            cell=f"{length}x{n}"
            endpoint,sig,_=collect.anchor(n,length)
            sets={mode:[[] for _ in P["orders"]] for mode in ("isolated","post")}
            same=[[] for _ in P["within_orders"]]
            gaps=[]
            for event,arm,mode,i,j in collect.schedule(n,length):
                r=take(event,arm=arm,mode=mode,sessions=n,prefix=length,pair=i,slot=j)["reply"]
                if event=="load":
                    require(r==dict(endpoint=endpoint,file_sha256=artifact[n,length]),"shared input bytes differ")
                elif event=="verify":
                    require(r==endpoint,"parent changed after replay")
                else:
                    require(r["signature"]==sig and len(r["decode_ns"])==7 and
                            all(type(t) is int and t>0 for t in r["decode_ns"]),"per-forward time or output mismatch")
                    if mode!="isolated":
                        require(r["tile_endpoint"]==endpoint and type(r["gap_ns"]) is int and r["gap_ns"]>=0 and
                                type(r["tile_ns"]) is int and r["tile_ns"]>0,"wrong conditioning tile")
                        if event in ("timed","within"):
                            gaps.append(r["gap_ns"])
                    if event=="timed":
                        sets[mode][i].append(r)
                    elif event=="within":
                        same[i].append(r)
            def summary(pairs,orders,control,limit=None,win=0):
                metrics=dict(decode=describe(pairs,orders,"C",control,lambda r:sum(r["decode_ns"]),limit),
                             per_step_ratios=[describe(pairs,orders,"C",control,lambda r:r["decode_ns"][j])["median_ratio"]
                                              for j in range(7)])
                if "tile_ns" in pairs[0][0]:
                    tile_limit=None if limit is None else (Fraction(98,100) if length==4096 else Fraction(105,100))
                    metrics["tile"]=describe(pairs,orders,"C",control,lambda r:r["tile_ns"],tile_limit,win)
                return metrics
            results={mode:summary(pp,P["orders"],"A",Fraction(105,100),6 if length==4096 else 0)
                     for mode,pp in sets.items()}
            all_pass &= all(m["decode"]["passed"] for m in results.values()) and results["post"]["tile"]["passed"]
            results["gap_ns"]={"median":median(gaps),"max":max(gaps)}
            results["snapshot_sha256"]=artifact[n,length]
            cells[cell]=results
            if length==4096:
                within[cell]=summary(same,P["within_orders"],"R")
    for a in "AC":
        stop(a)
    take("complete")
    require(next(rows,None) is None,"extra events")
    mem.append(start["initial"])
    require(all(type(m["free_percent"]) is int and 30<=m["free_percent"]<=100 and
                type(m["swapouts"]) is int and m["swapouts"]>=0 and m["swapouts"]==mem[0]["swapouts"] for m in mem),
            "memory guard failed")
    return dict(passed=all_pass,exact=True,cells=cells,within_candidate=within,
                min_free_percent=min(m["free_percent"] for m in mem),swapouts_delta=0,
                journal_sha256=sha(archive/"samekv.jsonl"))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=Path)
    print(json.dumps(score(p.parse_args().archive),indent=2))
