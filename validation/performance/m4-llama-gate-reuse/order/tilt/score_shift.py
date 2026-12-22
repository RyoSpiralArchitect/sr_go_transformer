# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Combine balanced triplets and verify the actual boundaries in each layer."""
import json
import gzip

if __package__:
    from .shift import HERE, SHIFTS, paired, schedule, validate
else:
    from shift import HERE, SHIFTS, paired, schedule, validate
from order.caller import evaluate
from hybrid.replay import summarize as matched


def summarize(rows, mode):
    triplets, controls = [], []
    arms = {a:[] for a in SHIFTS}
    for i, name in enumerate(("forward","reverse"),1):
        for pair in range(1,16):
            samples = [r for r in rows[mode+str(i)] if r["pair"] == pair]
            order = "".join(r["arm"] for r in samples)
            if len(order)==2:
                x,y = samples
                controls.append(dict(panel=name,order=order,
                                     ratio=sum(y["sample"]["ns"])/sum(x["sample"]["ns"])))
                continue
            group = {}
            for r in samples:
                arm = r["arm"]
                s = r["sample"]
                arms[arm].append(s)
                group[arm] = s["ns"] if mode=="T" else [sum(layer) for layer in s["Joined"]]
            # B, C and H denote the two references and the candidate in the prior scorer.
            translate = str.maketrans("BRS","BCH")
            triplets.append((name,order.translate(translate),{k.translate(translate):v for k,v in group.items()}))
    result = matched(triplets,controls)
    back = str.maketrans("BCH","BRS")
    for section in ("arms","comparisons"):
        result[section]={k.translate(back):v for k,v in result[section].items()}
    for ref in result["comparisons"].values():
        for metric in ref["metrics"].values():
            metric["strata"]={k.replace("H_", "S_"):v for k,v in metric["strata"].items()}
    if mode=="T":
        result["criteria_met"]=result.pop("advance")
        return result
    timing = {k:v["metrics"]["total"] for k,v in result["comparisons"].items()}
    details = {}
    for arm,records in arms.items():
        jobs = [jobs for s in records for step in s["Trace"] for jobs in step]
        n = len(jobs)
        paired.require(n==4704,"diagnostic coverage")
        last = [max(range(4),key=lambda p:layer[p][4]) for layer in jobs]
        finish = [sum(layer[p][4] for layer in jobs)/n for p in range(4)]
        details[arm]=dict(calls=n, last_by_position=[last.count(i) for i in range(4)],
                          share02=sum(p in (0,2) for p in last)/n,
                          finish_offsets_ns=finish,delta02_ns=(finish[0]+finish[2]-finish[1]-finish[3])/2,
                          tied=sum(sum(j[4]==layer[p][4] for j in layer)>1 for p,layer in zip(last,jobs)))
    return dict(dispatch_total=timing,positions=details,controls=controls)


def score():
    base = paired.load(HERE.parent.parent,"B.json")
    binaries = {}
    for mode in "GT":
        manifest = paired.load(HERE,mode+".json")
        paired.require(all(manifest[k]==base[k] for k in ("revision","go","fixture_sha256","sources")), "build drift")
        paired.require(manifest["diagnostic"]["mode"]==mode, "bad mode")
        binaries[mode]=manifest["binary_sha256"]
    paired.require(binaries["G"]!=binaries["T"], "duplicate executable")
    path = HERE/"journal.jsonl.gz"
    with gzip.open(path,"rb") as f:
        rows,env=evaluate.read(map(json.loads,f),sequence=schedule,verify=validate)
    return dict(environment=env,ordinary=summarize(rows,"T"), diagnostic=summarize(rows,"G"),
                binaries=binaries,journal=paired.probe.sha(path),
                sources={f:paired.probe.sha(HERE/f) for f in ("protocol.md","shift.py","build_shift.py",
                                                              "../caller/paired.py","../prepare.py")})


if __name__=="__main__":
    print(json.dumps(score(),indent=2))
