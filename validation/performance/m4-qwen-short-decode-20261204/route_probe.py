# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Count the grouped routes in a separate fixed-KV diagnostic build."""
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import sys

study, private, model, measured = (Path(s).resolve() for s in sys.argv[1:])
spec = importlib.util.spec_from_file_location("fixed",study/"fixed.py")
fixed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixed)
old, prior, probe, require = fixed.original, fixed.prior, fixed.probe, fixed.require
m = json.loads((measured/"B.json").read_bytes())
target = "cmd/monolith/monolith.go"
use = private/"witness"
use.mkdir()
with TemporaryDirectory() as temp:
    build = Path(temp)
    for name, digest in m["sources"].items():
        path = build/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(subprocess.check_output(
            ["git","show",f"{m['revision']}:{name}"],cwd=old.ROOT))
        require(probe.sha(path)==digest,"candidate production source differs")
    pkg = build/"cmd/monolith"
    old.fixture(pkg,"A")
    prefix = "func (w *decodeWorkspace) projectQwenQKV(e *kernelExecutor, b *Block) {"
    body = (build/target).read_text()
    require(body.count(prefix)==1,"wrong route marker")
    body=body.replace(prefix,"var witnessQKVCalls int\n\n"+prefix+"\n\twitnessQKVCalls++")
    gate="func (w *decodeWorkspace) projectQwenGateUp(e *kernelExecutor, b *Block) {"
    require(body.count(gate)==1,"wrong gate route marker")
    body=body.replace(gate,"var witnessGateCalls int\n\n"+gate+"\n\twitnessGateCalls++")
    (build/target).write_text(body)
    fixture = pkg/"fixed_comparison_test.go"
    s = fixture.read_text()
    start = "\tvar times [7]int64\n"
    s = s.replace(start,start+"\tvar groupedCalls, gateCalls [7]int\n")
    mark = "\tfor i, step := range s.steps {\n"
    s = s.replace(mark,mark+"\t\tpreviousGrouped, previousGate := witnessQKVCalls, witnessGateCalls\n")
    mark = "\t\ttimes[i] = time.Since(start).Nanoseconds()\n"
    s = s.replace(mark,mark+"\t\tgroupedCalls[i] = witnessQKVCalls - previousGrouped\n\t\tgateCalls[i] = witnessGateCalls - previousGate\n")
    mark = '"decode_ns": times, "signature": sig'
    require(s.count(mark)==1,"no sample timing")
    fixture.write_text(s.replace(mark,mark+', "grouped_calls": groupedCalls, "gate_up_calls": gateCalls'))
    env = probe.isolated_go_environment()
    require(probe.command("go","version",env=env)==prior.VERSION,"wrong Go")
    exe = use/"resident"
    subprocess.run(["go","test","-c","-trimpath","-buildvcs=false","-o",exe,"./cmd/monolith"],
                   cwd=build,env=env,check=True)
    hashes = {name:probe.sha(build/name) for name in (target,"cmd/monolith/fixed_comparison_test.go")}
    with ExitStack() as cleanup:
        data = Path(cleanup.enter_context(TemporaryDirectory()))
        prior.stage(model,data,prior.MODEL["files"])
        env.update(MONOLITH_RESIDENT_MODEL=str(data),MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),
                   MONOLITH_FIXED_SNAPSHOTS=str(measured/"snapshots"))
        log = cleanup.enter_context((use/"resident.log").open("xb"))
        resident = prior.Resident(exe,env,log)
        cleanup.callback(resident.stop)
        hello = resident.receive(240)
        endpoint, sig, _ = old.anchor(1,1024)
        load = resident.request("load",sessions=1,prefix=1024,ids=sig["ids"])
        require(load==dict(endpoint=endpoint,file_sha256=fixed.snapshot_sha()),"wrong canonical endpoint")
        samples = {mode:resident.request(mode) for mode in ("isolated","post")}
        for sample in samples.values():
            require(sample["grouped_calls"]==sample["gate_up_calls"]==[24]*7 and sample["signature"]==sig,"route or output differs")
        require(resident.request("verify")==endpoint,"mutated canonical parent")
        require(resident.request("quit")=={"stopped":True} and resident.proc.wait(30)==0,"resident failed")
        prior.save(use/"result.json",dict(revision=m["revision"],build=probe.sha(exe),
             measured_build=m["binary_sha256"],sources=hashes,canonical=load, workers=hello["workers"],
             grouped_calls={mode:{k:sample[k] for k in ("grouped_calls","gate_up_calls")} for mode,sample in samples.items()},signature=sig))
