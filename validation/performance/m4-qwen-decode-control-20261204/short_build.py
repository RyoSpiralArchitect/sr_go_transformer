#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build attributed servers from the verified #108 Go and assembly files."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from short_collect import HERE, PRIOR, http

ROOT = PRIOR.parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from context_sweep_timing import instrument_context_sweep


def instrument(path):
    instrument_context_sweep(path)
    text = path.read_text()
    start = "ids, err := prepareInput(ctx, e.Model, e.Tokenizer, prompt, s, framed)"
    edits = [
        ("timing := contextSweepTimingFrom(ctx)", "timing := new(contextSweepTiming)\n\tdefer shortRecord(timing)"),
        ("func attentionSevenKVRange(job *attentionKernel, lo, hi int) {",
         "func attentionSevenKVRange(job *attentionKernel, lo, hi int) {\n\tshortGrouped.Add(1)"),
        ("w, d, hd, group, layer, plan := job.w, job.dim, job.headDim, job.group, job.layer, job.plan",
         "shortPlain.Add(int64((job.rows*job.heads*hi)/job.plan.lanes - (job.rows*job.heads*lo)/job.plan.lanes))\n\t"
         + "w, d, hd, group, layer, plan := job.w, job.dim, job.headDim, job.group, job.layer, job.plan"),
        (start, "shortBegin := time.Now()\n\t" + start + "\n\tshortTokenize.Add(time.Since(shortBegin).Nanoseconds())"),
        ('e.queueLatency.write(w, "monolith_queue_wait_seconds")', 'shortWrite(w)\n\t\te.queueLatency.write(w, "monolith_queue_wait_seconds")'),
    ]
    for old,new in edits:
        http.require(text.count(old) == 1, "instrumentation site changed: " + old)
        text = text.replace(old,new)
    path.write_text(text)
    shutil.copyfile(ROOT/"testdata/probes/context_sweep_timing.go",path.parent/"short_timing.go")
    shutil.copyfile(HERE/"short_probe.go.txt",path.parent/"short_stats.go")


def build(out):
    out.mkdir(parents=True,exist_ok=False)
    env = http.probe.isolated_go_environment()
    http.require(http.probe.command("go","version",env=env)==http.SPEC["go"], "Go version mismatch")
    results = {}
    for arm,rev in http.SPEC["revisions"].items():
        with TemporaryDirectory(dir=out) as tmp:
            src=Path(tmp)
            record=http.json.loads((PRIOR/"http-freeze.json").read_bytes())["arms"][arm]
            for name,digest in record["sources"].items():
                raw=subprocess.check_output(["git","show",rev+":"+name],cwd=ROOT)
                http.require(hashlib.sha256(raw).hexdigest()==digest, "source digest mismatch: "+name)
                dest=src/name
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(raw)
            instrument(src/"cmd/monolith/monolith.go")
            exe=out/arm/"monolith"
            exe.parent.mkdir()
            compiled={str(path.relative_to(src)):http.probe.sha(path) for path in src.rglob("*") if path.is_file()}
            subprocess.run(["go","build","-trimpath","-buildvcs=false","-o",str(exe),"./cmd/monolith"],
                           cwd=src,env=env,check=True)
            results[arm]={"source_revision":rev,"sha256":http.probe.sha(exe),"compiled":compiled}
    http.write_new(out/"diagnostic-builds.json", results)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("out",type=Path)
    build(p.parse_args().out.resolve())
