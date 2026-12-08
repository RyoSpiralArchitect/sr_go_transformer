#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Measure nonoverlapping FFN intervals in a diagnostic fixed-KV resident."""
import argparse
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import platform
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-qwen-q8-single-20261208"
spec = importlib.util.spec_from_file_location("qwen_fixed", PREVIOUS / "fixed.py")
fixed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixed)
prior, probe, require = fixed.prior, fixed.probe, fixed.require
BASE = "7c79cfb973009cb36fcb1eb5bffb1821fd7b24eb"
SAMPLES = 8
STAGES = ("gate_up", "swiglu", "down", "head", "attention")
TARGET = "cmd/monolith/monolith.go"
FIXTURE = "cmd/monolith/fixed_comparison_test.go"


def replace(source, before, after):
    require(source.count(before) == 1, f"instrumentation anchor changed: {before}")
    return source.replace(before, after, 1)


def instrument(src):
    path = src / TARGET
    code = path.read_text()
    start = code.index("func (m *Model) prefillSelected(")
    stop = code.index("\nfunc (m *Model) Step(", start)
    body = code[start:stop]
    body = replace(body, "\tfor l, b := range m.Blocks {",
                   "\tvar ffnStart time.Time\n\tfor l, b := range m.Blocks {")
    for stage, (begin, end, indent) in enumerate((
        ("if groupGateUp {", "} else {", "\t\t"),
        ("for i, v := range w.G {\n\t\t\t\tw.G[i] = float32(float64(v)", "\n\t\t}", "\t\t\t"),
        ("if compactFFNBatch {\n\t\t\tlinearDecodeFFN(executor, w.Q, w.G,", "\n\t\taddBias(w.Q, b.DownB)", "\t\t"),
        ("linearHeadInto(executor, w.Logits", "\n\t}", "\t\t"),
        ("w.attend(executor, c, l, n, attention)", "\n", "\t\t"),
    )):
        lo = body.index(indent + begin)
        if stage == 0:
            # Include the grouped join and measure the fallback Up in the same bucket.
            hi = body.index("\n\t\t// Gate values", lo)
        else:
            hi = body.index(end, lo + len(indent + begin))
        body = (body[:lo] + indent + "if ffnMeasure { ffnStart = time.Now() }\n" + body[lo:hi]
                + "\n" + indent + f"if ffnMeasure {{ ffnTimes[{stage}] += time.Since(ffnStart).Nanoseconds() }}"
                + body[hi:])
    ifup = "\t\t\tif !groupGateUp {"
    body = replace(body, ifup, ifup+"\n\t\t\t\tif ffnMeasure { ffnStart = time.Now() }")
    anchor = "\t\t\t}\n\t\t\tif ffnMeasure { ffnStart = time.Now() }\n\t\t\tfor i, v := range w.G"
    body = replace(body, anchor, "\t\t\t\tif ffnMeasure { ffnTimes[0] += time.Since(ffnStart).Nanoseconds() }\n"+anchor)
    path.write_text(code[:start] + "var ffnMeasure bool\nvar ffnTimes [5]int64\n\n" + body + code[stop:])

    path = src / FIXTURE
    body = path.read_text()
    body = replace(body, "var times [7]int64", "var times [7]int64\n\tvar parts [7][5]int64")
    body = replace(body, "for i, step := range s.steps {\n", """for i, step := range s.steps {
		ffnTimes = [5]int64{}
		ffnMeasure = true
""")
    body = replace(body, "times[i] = time.Since(start).Nanoseconds()", """times[i] = time.Since(start).Nanoseconds()
		ffnMeasure = false
		parts[i] = ffnTimes""")
    body = replace(body, '"decode_ns": times, "signature": sig', '"decode_ns": times, "stage_ns": parts, "signature": sig')
    path.write_text(body)


def run(snapshot, canonical, out, revision):
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), cpu) == fixed.HOST, "requires Apple M4")
    env = probe.isolated_go_environment()
    require(probe.command("go", "version", env=env) == prior.VERSION, "requires the pinned Go compiler")
    out.mkdir()
    binary = out / "resident"
    with fixed.staged_sources(revision) as (src, record):
        instrument(src)
        record["overlay"] = {name: probe.sha(src / name) for name in (TARGET, FIXTURE)}
        subprocess.run(["go", "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                       cwd=src, env=env, check=True)
    record["diagnostic_binary"] = probe.sha(binary)
    record["driver"] = probe.sha(Path(__file__))
    prior.save(out / "build.json", record)
    initial = probe.memory()
    rows = []
    with ExitStack() as cleanup:
        model = Path(cleanup.enter_context(TemporaryDirectory(dir=out)))
        prior.stage(snapshot, model, prior.MODEL["files"])
        env.update(MONOLITH_RESIDENT_MODEL=str(model), MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),
                   MONOLITH_FIXED_SNAPSHOTS=str(canonical))
        log = cleanup.enter_context((out / "resident.log").open("xb"))
        child = prior.Resident(binary, env, log)
        cleanup.callback(child.stop)
        ready = child.receive(240)
        fixed.check_ready(ready, set())
        name, sessions, _, endpoint, signature, _, digest = next(fixed.cells())
        require(probe.sha(canonical / "1-1024.bin") == digest, "wrong stored canonical KV")
        require(child.request("load", sessions=sessions, prefix=1024, ids=signature["ids"])
                == dict(endpoint=endpoint, file_sha256=digest), "wrong resident snapshot")
        with (out / "phase.jsonl").open("x", buffering=1) as journal:
            for i in range(SAMPLES + 1):
                reply = child.request("isolated")
                row = dict(sample=i, cell=name, reply=reply, memory=probe.memory(), time_ns=time.monotonic_ns())
                print(json.dumps(row, separators=(",", ":")), file=journal)
                fixed.check_memory(row["memory"], initial)
                fixed.check_sample(reply, signature)
                rows.append(row)
        require(child.request("verify") == endpoint, "canonical parent changed")
        require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "unclean exit")
    prior.save(out / "run.json", dict(start_memory=initial, end_memory=probe.memory(), ready=ready,
                                    canonical_digest=digest, exact_parent=True, model=prior.MODEL["files"]))
    prior.save(out / "result.json", score(out))


def score(out):
    meta = json.loads((out / "run.json").read_bytes())
    build = json.loads((out / "build.json").read_bytes())
    _, _, _, _, signature, _, digest = next(fixed.cells())
    require(build["driver"] == probe.sha(Path(__file__)) and meta["canonical_digest"] == digest
            and meta["exact_parent"] is True and meta["model"] == prior.MODEL["files"], "diagnostic provenance differs")
    fixed.check_memory(meta["end_memory"], meta["start_memory"])
    fixed.check_ready(meta["ready"], set())
    data = [json.loads(line) for line in (out / "phase.jsonl").read_bytes().splitlines()]
    require(len(data) == SAMPLES + 1, "missing sample")
    totals, fractions = [], []
    last = 0
    for i, row in enumerate(data):
        require(row["sample"] == i and row["cell"] == "1024x1" and row["time_ns"] > last, "wrong sample order")
        last = row["time_ns"]
        fixed.check_memory(row["memory"], meta["start_memory"])
        steps = fixed.check_sample(row["reply"], signature)
        stages = row["reply"]["stage_ns"]
        require(len(stages) == 7 and all(len(x) == len(STAGES) and all(type(v) is int and v > 0 for v in x)
                and sum(x) <= ns for x, ns in zip(stages, steps)), "invalid stage intervals")
        if i:
            phases = dict(zip(STAGES, map(sum, zip(*stages))))
            phases["other"] = sum(steps) - sum(phases.values())
            totals.append(dict(total=sum(steps), **phases))
            fractions.append(phases["swiglu"] / sum(steps))
    return dict(exact=True, revision=build["revision"], sample_count=SAMPLES,
                median_ns={k: median(row[k] for row in totals) for k in totals[0]},
                serial_swiglu_fraction=median(fractions), journal_sha256=probe.sha(out / "phase.jsonl"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    live = actions.add_parser("run")
    for key in ("snapshot", "canonical", "out"):
        live.add_argument(key, type=Path)
    live.add_argument("--revision", default=BASE)
    offline = actions.add_parser("score")
    offline.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.action == "run":
        run(args.snapshot.resolve(), args.canonical.resolve(), args.out.resolve(), args.revision)
    else:
        print(json.dumps(score(args.out.resolve()), indent=2))
