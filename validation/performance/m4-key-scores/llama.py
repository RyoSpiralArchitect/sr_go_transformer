# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Profile one local Llama 3.2 3B snapshot, retaining its own identity."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from profile_driver import phase, BASE
import sys
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from context_sweep_current import instrument_context_sweep
from context_sweep_timing import STAGE_PROBE_FILES, summarize_stages
from measure_context_sweep import validate_completed
from quant_quality import sha


def run(model, out):
    out.mkdir()
    files = ["config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors.index.json"]
    index = json.loads((model / files[-1]).read_bytes())
    files += sorted(set(index["weight_map"].values()))
    cfg = json.loads((model / files[0]).read_bytes())
    assert (cfg["model_type"], cfg["hidden_size"], cfg["num_hidden_layers"],
            cfg["num_attention_heads"], cfg["num_key_value_heads"]) == ("llama", 3072, 28, 24, 8)
    assert all(Path(name).name == name for name in files)
    record = dict(revision=BASE, files={name: sha(model / name) for name in files}, cases={})
    env = phase.probe.isolated_go_environment()
    exe = out / "probe"
    with phase.fixed.staged_sources(BASE) as (src, _):
        for name in STAGE_PROBE_FILES:
            shutil.copyfile(ROOT / name, src / "cmd/monolith" / Path(name).name)
        instrument_context_sweep(src / phase.TARGET)
        target = src / phase.TARGET
        code = phase.replace(target.read_text(), "\t\tif groupGateUp {",
            "\t\tllamaTrial := trialGate && n == 1 && d == 3072 && c.Hidden == 8192 && b.Gate.Q4 != nil && b.Up.Q4 != nil && b.Gate.q4Native && b.Up.q4Native && quantizedNarrowInputsFit(input)\n"
            "\t\tif llamaTrial { trialProjectGateUp(executor, w, &m.Blocks[l]) } else if groupGateUp {")
        target.write_text(phase.replace(code,"if !groupGateUp {","if !groupGateUp && !llamaTrial {"))
        shutil.copyfile(Path(__file__).with_name("llama_gate_test.go.txt"), src/"cmd/monolith/llama_gate_test.go")
        fixture = src/"cmd/monolith/context_sweep_perf_test.go"
        mark = 't.Logf("%s %d sessions, %d-token prefix complete"'
        fixture.write_text(phase.replace(fixture.read_text(),mark,
            'if sessions == 1 { record(map[string]any{"event":"gate_trial","prefix":length,"replays":trialGateReplay(t,ctx,m,e,&decode,caches,logits,r)}) }\n'+mark))
        subprocess.run(["go","test","-c","-trimpath","-o",exe,"./cmd/monolith"], cwd=src,env=env,check=True)
    record["probe_sha256"] = sha(exe)
    for sessions in (1, 2):
        folder = out / f"s{sessions}"
        folder.mkdir()
        env.update(MONOLITH_SWEEP_MODEL=str(model),MONOLITH_SWEEP_CORPUS=str(ROOT/"validation/quality/corpus.json"),
                   MONOLITH_SWEEP_OUTPUT=str(folder),MONOLITH_SWEEP_FORMAT="f16",
                   MONOLITH_SWEEP_SESSIONS=str(sessions),MONOLITH_SWEEP_LENGTHS="128,1024")
        subprocess.run([exe,"-test.run=^TestHFContextSweep$","-test.v","-test.timeout=45m"], env=env,check=True)
        events = [json.loads(x) for x in (folder/"cases.jsonl").read_bytes().splitlines()]
        validate_completed([e for e in events if e["event"] != "gate_trial"],"f16",sessions,[128,1024],True)
        record["cases"][str(sessions)] = {e["prefix"]:summarize_stages(e["replays"],False)
                                          for e in events if e["event"]=="stages"}
    (out/"result.json").write_text(json.dumps(record,indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model",type=Path)
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    run(args.model.resolve(),args.out.resolve())
