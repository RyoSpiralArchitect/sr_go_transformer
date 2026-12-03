#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay both 1024-by-one journals and resolve the prespecified reproducibility test."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
from statistics import median

from short_collect import HERE, NAMES, PRIOR, PROTOCOL, SPEC, http

need = http.require


def journal(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def norms(row):
    return row["tokens"], row["done"]


def measured(row):
    before,after=row["metrics0"],row["metrics1"]
    n=row["length"]
    delta={}
    for name,count in zip(NAMES,(1,1,(n+31)//32)):
        (c0,t0),(c1,t1)=before[name],after[name]
        need(all(type(x) is int and x>=0 for x in (c0,t0,c1,t1)) and c1-c0==count and t1>=t0,
             "unexpected histogram sample count or sum")
        delta[name]=t1-t0
    client=row["response"]["first"]-row["response"]["begin"]
    delta["ttft"]=client
    delta["client_remainder"]=client-delta["first_token"]
    delta["engine_remainder"]=delta["first_token"]-delta["queue_wait"]-delta["batch_compute"]
    need(min(delta.values()) >= 0, "negative exclusive span")
    return delta


def reproduced(ratios, controls):
    limit = Fraction(105, 100)
    return (sum(r > limit for r in ratios) >= 3 and median(ratios) > limit
            and median(ratios) - 1 > max(controls))


def replay(path, phase, diag_builds=None):
    rows=iter(journal(path))
    memory=[]
    last=-1
    def take(event, **fields):
        nonlocal last
        r=next(rows,None)
        need(r and r["event"]==event and all(r[k]==v for k,v in fields.items()),"missing or reordered "+event)
        need(type(r["time_ns"]) is int and r["time_ns"]>last,"event clock changed")
        last=r["time_ns"]
        memory.append(r["memory"])
        return r
    freeze=json.loads((PRIOR/"http-freeze.json").read_bytes())
    need(freeze["inputs"] == http.inputs(), "historical inputs changed")
    historical={}
    for r in journal(PRIOR/"http.jsonl"):
        if r["event"] in ("warm","timed") and r["sessions"]==1 and r["length"] in (8,1024):
            result=norms(r["responses"][0])
            need(historical.setdefault(r["length"],result)==result,"inconsistent historical output")
    binaries={a:freeze["arms"][a]["sha256"] for a in "AB"}
    if phase=="diagnostic":
        binaries=diag_builds
        for a in "AB":
            record=binaries[a]
            need(record["source_revision"]==freeze["arms"][a]["revision"] and
                 len(record["sha256"])==64 and record["sha256"]!=freeze["arms"][a]["sha256"], "wrong diagnostic build")
            compiled=record["compiled"]
            plain=freeze["arms"][a]["sources"].copy()
            plain.pop("cmd/monolith/monolith.go")
            need(all(compiled.get(f)==digest for f,digest in plain.items()) and
                 compiled["cmd/monolith/short_stats.go"]==http.probe.sha(HERE/"short_probe.go.txt") and
                 compiled["cmd/monolith/short_timing.go"]==http.probe.sha(PRIOR.parents[2]/"testdata/probes/context_sweep_timing.go"),
                 "wrong common or injected sources")
    start=take("start",phase=phase,collector=http.probe.sha(HERE/"short_collect.py"),
               protocol=http.probe.sha(PROTOCOL),freeze=http.probe.sha(PRIOR/"http-freeze.json"),binaries=binaries)
    memory.append(start["initial"])
    observed=[]
    ratios=[]
    controls=[]
    pids=set()
    for wave,seq in enumerate(SPEC["orders"][phase]):
        order=SPEC["start_orders"][wave]
        live={}
        latest={}
        metrics={}
        for a in order:
            ready=take("ready",wave=wave,arm=a)
            pid=ready["pid"]
            need(type(pid) is int and pid>0 and pid not in pids,"server process reused")
            pids.add(pid)
            live[a]=pid
            latest[a]=ready["health"]
            initial=http.check_idle(latest[a])
            need(all(initial[key]==0 for key in ("submitted","completed","released","ticks","generated_tokens","input_tokens")),
                 "server was not fresh")
        for idx,arms in enumerate([order,*seq],-1):
            pair=[]
            for slot,a in enumerate(arms):
                n=8 if idx==-1 else 1024
                prev=last
                r=take("warm" if idx==-1 else "timed",wave=wave,pair=idx,slot=slot,arm=a,length=n,pid=live[a])
                resp=r["response"]
                need(prev<resp["begin"]<resp["first"]<=resp["end"]<=last and r["before"]==latest[a],"overlap or state drift")
                http.check_group(r["before"],r["after"],[resp],n,1)
                need(norms(resp)==historical[n],"streamed output mismatch")
                latest[a]=r["after"]
                need(metrics.get(a,r["metrics0"])==r["metrics0"],"discontinuous histogram counters")
                if idx==-1:
                    need(all(x==0 if isinstance(x,int) else x==[0,0] for x in r["metrics0"].values()),"warm counters not fresh")
                metrics[a]=r["metrics1"]
                spans=measured(r)
                if phase=="diagnostic":
                    extra={k.removeprefix("short_probe_"):v-r["metrics0"][k] for k,v in r["metrics1"].items()
                           if k.startswith("short_probe_")}
                    need(all(type(v) is int and v>=0 for v in extra.values()),"invalid stage counter")
                    forwards=(n+31)//32
                    need(extra["seven_calls"]==0 and extra["plain_tasks"]==n*24*14 and
                         extra["attention_calls"]==24*forwards and extra["layer_projection_calls"]==7*24*forwards and
                         extra["output_head_calls"]==1,"dispatch or projection count mismatch")
                    spans.update(extra)
                    spans["compute_remainder"]=spans["batch_compute"]-sum(extra[k] for k in ("attention_ns","layer_projection_ns","output_head_ns"))
                    need(spans["compute_remainder"]>=0,"overlapping stage spans")
                if idx>=0:
                    observed.append(dict(wave=wave,pair=idx,slot=slot,arm=a,**spans))
                    pair.append(spans["ttft"])
            if idx>=0:
                r=Fraction(pair[1],pair[0])
                if arms in ("AA","BB"):
                    controls.append(abs(1-r))
                else:
                    ratios.append(r if arms=="AB" else 1/r)
        for a in order:
            stop=take("stopped",wave=wave,arm=a,pid=live[a],code=0)
            need(stop["health"]==latest[a],"unexpected work before stop")
    take("complete")
    need(next(rows,None) is None,"extra event")
    free=min(v["free_percent"] for v in memory)
    swaps={v["swapouts"] for v in memory}
    need(free>=30 and len(swaps)==1,"memory guard failed")
    by_arm={a:{k:median(v[k] for v in observed if v["arm"]==a) for k in observed[0]
               if k not in ("wave","arm","slot","pair")} for a in "AB"}
    result=dict(pairs_B_over_A=list(map(str,ratios)),paired_median_B_over_A=str(median(ratios)),medians=by_arm,
                observations=observed,min_free_percent=free,new_swapouts=0,parity=True,journal_sha256=http.probe.sha(path))
    if phase=="ordinary":
        result["same_executable_abs_changes"]=list(map(str,controls))
        result["historical_excess_reproduced"]=reproduced(ratios,controls)
    return result


def score(folder):
    builds=json.loads((folder/"diagnostic-builds.json").read_bytes())
    ordinary=replay(folder/"ordinary.jsonl","ordinary")
    need(journal(folder/"ordinary.jsonl")[-1]["time_ns"] < journal(folder/"diagnostic.jsonl")[0]["time_ns"],"phases overlap")
    return {"ordinary":ordinary,"diagnostic":replay(folder/"diagnostic.jsonl","diagnostic",builds)}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder",type=Path)
    print(json.dumps(score(cli.parse_args().folder),indent=2))
