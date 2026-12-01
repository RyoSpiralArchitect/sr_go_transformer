#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Exercise real Down boundaries and benchmark the two projected activation rows."""

import argparse
import json
from pathlib import Path
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from down import HERE, SPEC, compile_files, design, probe, replay, sources
from trial import golden, replace_once, same_json, stage

AUX_SHA = "71f889e29c1fd091bb6056fb42f9dd1cbd6cbe435666e25e885e32ecb33ed8b4"
REFERENCE_DOWN = """func linearDecodeDown(e *kernelExecutor, y, x []float32, w *Param, n, sessions int) {
    linearIntoWithExecutor(e, y, x, w, n)
}"""
WIDE_COUNTER = """func observeWideCalls(o *downObservation) func() {
    original := q4DownWidePairDot
    q4DownWidePairDot = func(x,z []float32,p,q []byte,a,b []float32)(float32,float32,float32,float32){
        o.wideCalls.Add(1)
        return original(x,z,p,q,a,b)
    }
    return func(){q4DownWidePairDot=original}
}"""


LOAD_CONTROL_SHA = "54cd234a7dc58b34382423dffe5b7c62de2de4b3b4953e51c80557a1613a3377"
LOAD_SWITCH = """func selectBenchmarkLoad(b *testing.B, mode string) {
    if !q4AutoProjections || q4DownWidePairDot == nil {b.Fatal("expected automatic native Down")}
    original := q4DownWidePairDot
    switch mode {
    case "8": q4DownWidePairDot = dotQ4FFNPairNEON
    case "16": q4DownWidePairDot = dotQ4DownPairWideNEON
    default: b.Fatal("unknown benchmark kernel", mode)
    }
    b.Cleanup(func(){q4DownWidePairDot=original})
    fmt.Printf("M4LOAD %s\\n", mode)
}"""


def build(fixture, out, go):
    design()
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("unexpected Go")
    manifest = {}
    for arm, ref in (("A", SPEC["base"]), ("B", SPEC["candidate"])):
        source = sources(fixture, ref)
        micro = {k: v for k, v in source.items() if not k.endswith("_test.go")}
        bench = (HERE / "projection_test.go.txt").read_bytes()
        if arm == "A":
            bench += ("\n" + REFERENCE_DOWN + '\nfunc selectBenchmarkLoad(b *testing.B, mode string){b.Fatal("requires candidate executable")}' + "\n").encode()
        else:
            bench += ("\n" + LOAD_SWITCH + "\n").encode()
        micro["cmd/monolith/projection_test.go"] = bench
        manifest["micro-" + arm] = compile_files(micro, out / ("micro-" + arm), go, env)
        runtime = "cmd/monolith/monolith.go"
        entry = "cmd/monolith/resident_test.go"
        call = (b"linearIntoWithExecutor(executor, w.Q, w.G, b.Down, n)" if arm == "A"
                else b"linearDecodeDown(executor, w.Q, w.G, b.Down, n, sessions)")
        source[runtime] = replace_once(source[runtime], call,
            b"downInput(l,n,w.G[:n*b.Down.Cols])\n" + call + b"\ndownOutput(l,n,w.Q[:n*b.Down.Rows])")
        source[entry] = replace_once(source[entry], b'case "quit":',
            b'case "down":\nreply(observeDown(t,ctx,c,req.Sessions))\ncase "quit":')
        hook = WIDE_COUNTER if arm == "B" else "func observeWideCalls(*downObservation) func(){return func(){}}"
        source["cmd/monolith/down_witness_test.go"] = (HERE / "witness_test.go.txt").read_bytes() + ("\n" + hook + "\n").encode()
        manifest["witness-" + arm] = compile_files(source, out / ("witness-" + arm), go, env)
    (out / "aux-builds.json").write_text(json.dumps(manifest, indent=2) + "\n")


def manifest():
    design()
    path = HERE / "aux-builds.json"
    if probe.sha(path) != AUX_SHA:
        raise ValueError("auxiliary source or binary identities differ")
    return json.loads(path.read_bytes())


def executable(builds, key):
    binary = builds / key / "resident.test"
    if probe.sha(binary) != manifest()[key]["binary"]:
        raise ValueError("unexpected executable")
    return binary


def environment():
    if probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != SPEC["cpu"]:
        raise ValueError("requires Apple M4")
    env = probe.isolated_go_environment()
    env.pop("M4_DOWN_BENCH_LOAD", None)
    return env


CASES = [f"{role}/rows{rows}/workers{workers}" for role in ("GateUp", "Down")
         for rows in (1, 2) for workers in (1, 4)] + ["DownOnePrompt/rows2/workers4"]


def micro(builds, out):
    env = environment()
    out.mkdir(parents=True, exist_ok=False)
    binaries = {a: executable(builds, "micro-" + a) for a in "AB"}
    with (out / "micro.jsonl").open("x", buffering=1) as log:
        def emit(**row):
            print(json.dumps(row, separators=(",", ":")), file=log)
        for arm, binary in binaries.items():
            raw = subprocess.check_output([binary, "-test.run=^TestM4DownVectors$", "-test.v"], env=env, text=True)
            emit(event="vectors", arm=arm, binary=probe.sha(binary), raw=raw)
        for rnd, order in enumerate(SPEC["micro"]["rounds"]):
            for arm in order:
                binary = binaries[arm]
                raw = subprocess.check_output([binary, "-test.run=^$", "-test.bench=^BenchmarkM4Down$",
                    "-test.benchtime=" + str(SPEC["micro"]["iterations"]) + "x", "-test.benchmem"], env=env, text=True)
                emit(event="bench", round=rnd, arm=arm, binary=probe.sha(binary), raw=raw)


def load_control():
    path = HERE / "load-control.json"
    if probe.sha(path) != LOAD_CONTROL_SHA:
        raise ValueError("load-width diagnostic changed")
    return json.loads(path.read_bytes())


def measure_widths(builds, out):
    spec = load_control()
    binary = executable(builds, "micro-B")
    env = environment()
    with (out / "widths.jsonl").open("x", buffering=1) as log:
        for rnd, order in enumerate(spec["order"]):
            for arm in order:
                width = spec["load_bytes"][arm]
                raw = subprocess.check_output([binary, "-test.run=^$", "-test.bench=^BenchmarkM4Down$/^Down$/^rows2$/^workers4$",
                          "-test.benchtime=" + str(spec["iterations"]) + "x", "-test.benchmem"],
                          env=dict(env, M4_DOWN_BENCH_LOAD=str(width)), text=True)
                print(json.dumps(dict(round=rnd, arm=arm, load_bytes=width, binary=probe.sha(binary), raw=raw)), file=log)


def replay_widths(path):
    spec = load_control()
    events = iter(map(json.loads, path.read_bytes().splitlines()))
    binary = manifest()["micro-B"]["binary"]
    ratios = []
    for rnd, order in enumerate(spec["order"]):
        times = {}
        for arm in order:
            row = next(events, {})
            width = spec["load_bytes"][arm]
            if not all(same_json(row.get(k), v) for k, v in dict(round=rnd, arm=arm, binary=binary, load_bytes=width).items()):
                raise ValueError("load-width binary or crossover differs")
            if re.findall(r"^M4LOAD (\d+)$", row["raw"], re.M) != [str(width)]:
                raise ValueError("load selection was not confirmed")
            samples = benchmark_rows(row["raw"])
            if len(samples) != 1 or samples[0][0] != spec["case"]:
                raise ValueError("unexpected load-width case")
            _, count, duration, allocated, allocs = samples[0]
            if int(count) != spec["iterations"] or float(duration) <= 0 or int(allocated) or int(allocs):
                raise ValueError("invalid load-width sample")
            times[arm] = float(duration)
        ratios.append(times["B"] / times["A"])
    end = object()
    if next(events, end) is not end:
        raise ValueError("trailing load-width events")
    return dict(median_ratio=median(ratios), wins=sum(r < 1 for r in ratios), rounds=ratios, sha256=probe.sha(path))


def benchmark_rows(raw):
    return re.findall(r"^BenchmarkM4Down/(\S+)-4\s+(\d+)\s+([\d.]+) ns/op\s+(\d+) B/op\s+(\d+) allocs/op$", raw, re.M)


def replay_micro(path):
    identities = manifest()
    events = iter(map(json.loads, path.read_bytes().splitlines()))
    def take(arm, **fields):
        row = next(events, {})
        if any(not same_json(row.get(k), v) for k, v in dict(fields, arm=arm, binary=identities["micro-" + arm]["binary"]).items()):
            raise ValueError("unexpected micro event")
        return row["raw"]
    vectors = []
    for arm in "AB":
        values = re.findall(r"M4VECTOR (\S+) ([a-f0-9]{64}) ([a-f0-9]{64})", take(arm, event="vectors"))
        if [v[0] for v in values] != CASES:
            raise ValueError("incomplete vector evidence")
        vectors.append(values)
    if vectors[0] != vectors[1]:
        raise ValueError("projection inputs or outputs differ")
    ratios = {case: [] for case in CASES}
    maximum_bytes = maximum_allocs = 0
    for rnd, order in enumerate(SPEC["micro"]["rounds"]):
        timings = {}
        for arm in order:
            raw = take(arm, event="bench", round=rnd)
            rows = benchmark_rows(raw)
            if [v[0] for v in rows] != CASES:
                raise ValueError("incomplete projection timings")
            timings[arm] = {}
            for case, iterations, duration, allocated, allocs in rows:
                if int(iterations) != SPEC["micro"]["iterations"] or float(duration) <= 0:
                    raise ValueError("invalid projection iterations or timing")
                maximum_bytes = max(maximum_bytes, int(allocated))
                maximum_allocs = max(maximum_allocs, int(allocs))
                timings[arm][case] = float(duration)
        for case in CASES:
            ratios[case].append(timings["B"][case] / timings["A"][case])
    end = object()
    if next(events, end) is not end:
        raise ValueError("trailing micro events")
    cases = {k: dict(median_ratio=median(v), wins=sum(x < 1 for x in v), rounds=v) for k, v in ratios.items()}
    rule = SPEC["micro"]
    target = cases[rule["primary"]]
    return dict(cases=cases, sha256=probe.sha(path), max_bytes_per_op=maximum_bytes, max_allocs_per_op=maximum_allocs,
                passed=maximum_bytes == maximum_allocs == 0 and target["median_ratio"] < rule["max_median_ratio"]
                and target["wins"] >= rule["minimum_wins"])


def witness(snapshot, builds, out):
    env = environment()
    start, _, _ = golden(SPEC["target"])
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(dir=out) as stage_dir, (out / "witness.jsonl").open("x", buffering=1) as log:
        stage(snapshot, Path(stage_dir), start["files"])
        env.update(MONOLITH_RESIDENT_MODEL=stage_dir, MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
        for arm in "AB":
            binary = executable(builds, "witness-" + arm)
            with (out / (arm + ".log")).open("xb") as err:
                worker = probe.Worker(binary, env, err)
                try:
                    info = worker.receive(300)
                    for n in (1, 2):
                        case = dict(sessions=n, prefix=128, kv="f16")
                        warm = worker.ask("prepare", case, 300)
                        seen = worker.ask("down", case, 180)
                        row = dict(arm=arm, sessions=n, binary=probe.sha(binary), ready=info, warm=warm, witness=seen)
                        print(json.dumps(row, separators=(",", ":")), file=log)
                    if worker.ask("quit") != {"stopped": True} or worker.proc.wait(10):
                        raise ValueError("unclean witness exit")
                finally:
                    worker.stop()


def replay_witness(path):
    identities = manifest()
    _, ready, warms = golden(SPEC["target"])
    events = iter(map(json.loads, path.read_bytes().splitlines()))
    checkpoints = {}
    for arm in "AB":
        for n in (1, 2):
            r = next(events, {})
            expected = dict(ready, executor_bytes=SPEC["candidate_executor_bytes"]) if arm == "B" else ready
            if not all(same_json(r.get(k), v) for k, v in dict(arm=arm, sessions=n, ready=expected,
                    binary=identities["witness-" + arm]["binary"], warm=warms[n]).items()):
                raise ValueError("witness startup, checkpoint or executable differs")
            observed = r["witness"]
            shape = (observed["inputs"], observed["outputs"])
            if (not all(re.fullmatch("[a-f0-9]{64}", h) for h in shape)
                or not same_json(observed["boundaries"], 7 * 28)
                or not same_json(observed["wide_calls"], 7 * 28 * 1536 if (arm, n) == ("B", 2) else 0)
                or not same_json(observed["signature"], warms[n]["decode"])
                or arm == "B" and checkpoints[n] != shape):
                raise ValueError("wrong Down boundary, full output or actual wide-kernel count")
            checkpoints[n] = shape
    end = object()
    if next(events, end) is not end:
        raise ValueError("trailing witness events")
    return dict(sha256=probe.sha(path), matched=True)


def assess(directory):
    resident = replay(directory)
    micro = replay_micro(directory / "micro.jsonl")
    boundaries = replay_witness(directory / "witness.jsonl")
    return dict(resident=resident, micro=micro, witness=boundaries, load_control=replay_widths(directory / "widths.jsonl"),
                qualified=resident["resident_passed"] and micro["passed"] and boundaries["matched"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for name, args in (("build", ("fixture","out")), ("micro", ("builds","out")), ("witness", ("snapshot","builds","out"))):
        sub = subs.add_parser(name)
        for arg in args:
            sub.add_argument(arg, type=Path)
        if name == "build":
            sub.add_argument("--go", default="go")
    scoring = subs.add_parser("score")
    scoring.add_argument("--directory", type=Path, default=HERE)
    a = parser.parse_args()
    if a.action == "build":
        build(a.fixture.resolve(), a.out.resolve(), a.go)
    elif a.action == "score":
        print(json.dumps(assess(a.directory), indent=2, allow_nan=False))
    elif a.action == "witness":
        witness(a.snapshot.resolve(), a.builds.resolve(), a.out.resolve())
    else:
        micro(a.builds.resolve(), a.out.resolve())
        measure_widths(a.builds.resolve(), a.out.resolve())
