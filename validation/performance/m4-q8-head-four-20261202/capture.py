#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare two native Q8 output tiles on captured Llama head inputs."""
import argparse
import json
from pathlib import Path
import platform
import re
from statistics import median
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-down-four-outputs-20261202"))
import measure_tiles as tiles
from assess_tiles import positive_int, require, summary

down, probe, same = tiles.down, tiles.probe, tiles.same
GO_FILE = "cmd/monolith/q8_head_darwin_arm64.go"
HOOK = "cmd/monolith/captured_head_test.go"
HEAD = b"linearHeadInto(executor, w.Logits[:heads*c.Vocab], w.N[:heads*d], head, heads)"


def read(path):
    return json.loads(path.read_bytes())


def go_body(src):
    pattern = rb"(?ms)^func linearQ8HeadNEON\(.*?^}"
    matches = re.findall(pattern, src)
    require(len(matches) == 1, "expected the complete native Q8 head")
    return matches[0]


def count_body(body, name, four):
    result = tiles.replace_once(body, b"func linearQ8HeadNEON(", b"func " + name + b"(")
    pair = b"a, b, c, d := dotQ8HeadNEON("
    result = tiles.replace_once(result, pair, b"headPairCalls.Add(1)\n" + pair)
    quad = b"dotQ8HeadFourNEON(x0, x1,"
    if four:
        result = tiles.replace_once(result, quad, b"headFourCalls.Add(1)\n" + quad)
    else:
        require(quad not in result, "unexpected four-output call in release")
    return result


def build(fixture, dest, go):
    spec = read(HERE / "protocol.json")
    down.design()
    require(probe.sha(tiles.HERE / "protocol.json") == spec["projection_protocol"] == tiles.SPEC_SHA,
            "projection schedule differs")
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == tiles.SPEC["go"], "wrong compiler")
    release = down.sources(fixture, spec["release"])
    candidate = down.sources(fixture, spec["candidate"])
    # A uses the complete released head body, B the candidate's automatic dispatcher.
    pair = go_body(release[GO_FILE])
    four = go_body(candidate[GO_FILE])
    release_name = tiles.replace_once(pair, b"func linearQ8HeadNEON(", b"func releaseHeadNEON(")
    runtime = "cmd/monolith/monolith.go"
    candidate[runtime] = tiles.replace_once(candidate[runtime], HEAD, HEAD.replace(b"linearHeadInto", b"recordHead"))
    resident = "cmd/monolith/resident_test.go"
    candidate[resident] = tiles.replace_once(candidate[resident], b"var c *residentCase",
                                              b"var fixed *capturedHead\nvar c *residentCase")
    commands = tiles.COMMANDS.replace(b"captureRealDown", b"captureRealHead")
    candidate[resident] = tiles.replace_once(candidate[resident], b'case "quit":', commands)
    candidate[HOOK] = b"\n\n".join(((HERE / "capture.go.txt").read_bytes(), release_name,
                                     count_body(pair, b"countReleaseHeadNEON", False),
                                     count_body(four, b"countCandidateHeadNEON", True))) + b"\n"
    dest.mkdir(parents=True, exist_ok=False)
    manifest = down.compile_files(candidate, dest, go, env)
    manifest.update(revision=spec["candidate"], release=spec["release"],
                    protocol=probe.sha(HERE / "protocol.json"), go=tiles.SPEC["go"])
    (dest / "build.json").write_text(json.dumps(manifest, indent=2) + "\n")


def header():
    spec, pins, manifest = [read(HERE / name) for name in ("protocol.json", "pins.json", "build.json")]
    require(probe.sha(tiles.HERE / "protocol.json") == spec["projection_protocol"] == tiles.SPEC_SHA,
            "benchmark schedule differs")
    for key in ("protocol", "build", "reference"):
        require(pins[key] == probe.sha(HERE / (key + ".json")), "wrong pinned " + key)
    require(manifest["revision"] == spec["candidate"] and manifest["release"] == spec["release"]
            and manifest["protocol"] == pins["protocol"], "wrong capture revisions")
    start, _, _ = tiles.parent.golden("llama32-3b")
    return dict(cpu=tiles.SPEC["cpu"], system=["Darwin", "arm64"], release=manifest["release"],
                candidate=manifest["revision"], protocol=pins["protocol"], build=pins["build"],
                reference=pins["reference"], binary=manifest["binary"], driver=probe.sha(Path(__file__)),
                revision=start["revision"], files=start["files"], corpus=probe.sha(probe.CORPUS))


class Outputs:
    def __init__(self):
        _, self.ready, warms = tiles.parent.golden("llama32-3b")
        self.warm = warms[2]
        calls = read(HERE / "reference.json")["cases"]["2"]["calls"]
        require(len(calls) == 7 and self.ready["executor_bytes"] == 120, "wrong reference geometry")
        self.inputs = [v["input_sha256"] for v in calls]
        self.outputs = [v["output_sha256"] for v in calls]
        require(all(re.fullmatch("[0-9a-f]{64}", s) for s in self.inputs + self.outputs)
                and len(set(self.inputs)) == len(set(self.outputs)) == 7, "invalid reference hashes")
        self.weights = None

    def check(self, phase, op, pid, v):
        if phase == "ready":
            expected = self.ready
        elif phase == "prepare":
            expected = self.warm
        elif phase in ("capture", "seal"):
            weights = {key: v[key] for key in ("weight_sha256", "scale_sha256")}
            require(all(isinstance(val, str) and re.fullmatch("[0-9a-f]{64}", val) for val in weights.values()),
                    "invalid Q8 weight digest")
            if self.weights is None:
                self.weights = weights
            expected = dict(pid=pid, inputs=self.inputs, outputs=self.outputs, boundaries=7, **self.weights)
            if phase == "capture":
                expected["signature"] = self.warm["decode"]
        elif phase == "witness":
            tile = int(op.split("-")[1])
            expected = dict(pid=pid, tile=tile, pair_calls=7*64128 if tile == 2 else 0,
                            four_calls=7*32064 if tile == 4 else 0, outputs=self.outputs)
        elif phase in ("prime", "pair"):
            expected = dict(pid=pid, tiles=list(map(int, op.split("/"))), outputs=[self.outputs, self.outputs])
            v = {key: v.get(key) for key in expected}
        else:
            expected = {"stopped": True}
        require(same(v, expected), "wrong operands, routing or outputs at " + op)


def collect(snapshot, builds, dest):
    info, outputs = header(), Outputs()
    require([platform.system(), platform.machine()] == info["system"] and
            probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == info["cpu"], "requires Apple M4")
    binary = builds / "resident.test"
    require(probe.sha(binary) == info["binary"] and probe.sha(builds / "build.json") == info["build"],
            "different capture build")
    dest.mkdir(parents=True, exist_ok=False)
    with (dest / "events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=dest) as temp:
        def emit(**row):
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=log)
        initial = probe.memory()
        emit(phase="start", header=info, memory=initial)

        def guard(m):
            if m["free_percent"] < tiles.SPEC["limits"]["min_free_percent"] or m["swapouts"] != initial["swapouts"]:
                emit(phase="memory_stop", memory=m)
                raise ValueError("host memory outside the protocol")
            return m

        guard(initial)
        tiles.parent.stage(snapshot, Path(temp), info["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=temp, MONOLITH_M4_GPT2="0",
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS))
        case = dict(sessions=2, prefix=128, kv="f16")
        for run, design in enumerate(tiles.SPEC["runs"]):
            with (dest / f"process-{run}.log").open("xb") as stderr:
                before_load = guard(probe.memory())
                child = probe.Worker(binary, env, stderr)
                try:
                    for phase, op in tiles.schedule(design):
                        before = before_load if phase == "ready" else guard(probe.memory())
                        begin = time.monotonic_ns()
                        if phase == "ready":
                            result = child.receive(300)
                        else:
                            result = child.ask(op, case if phase == "prepare" else None, seconds=300)
                        end = time.monotonic_ns()
                        after = probe.memory()
                        emit(phase=phase, op=op, run=run, pid=child.proc.pid, before=before, after=after,
                             begin=begin, end=end, result=result)
                        outputs.check(phase, op, child.proc.pid, result)
                        guard(after)
                    code = child.proc.wait(10)
                    emit(phase="exit", run=run, pid=child.proc.pid, code=code)
                    require(code == 0, "unclean capture exit")
                finally:
                    child.stop()
            print("Completed head capture process", run + 1, flush=True)


def score_screen(path):
    expected, outputs = header(), Outputs()
    events = iter(map(json.loads, path.read_bytes().splitlines()))

    def take(**fields):
        row = next(events, None)
        require(isinstance(row, dict) and all(k in row and same(row[k], v) for k, v in fields.items()),
                "missing or out-of-order event")
        return row

    start = take(phase="start", header=expected)
    swapouts = start["memory"]["swapouts"]
    free, pids, end = [], set(), 0
    limits = tiles.SPEC["limits"]

    def memory(m):
        require(positive_int(m["swapouts"], 0) and m["swapouts"] == swapouts
                and positive_int(m["free_percent"], limits["min_free_percent"]) and m["free_percent"] <= 100,
                "invalid memory observation")
        free.append(m["free_percent"])

    memory(start["memory"])
    per_process, ratios = [], []
    by_first = {2: [], 4: []}
    controls = {2: [], 4: []}
    samples = {tile: {key: [] for key in ("ns", "allocations", "bytes", "gc")} for tile in (2, 4)}
    measured = 0
    for run, design in enumerate(tiles.SPEC["runs"]):
        sequence = 0
        run_ratios = []
        for phase, op in tiles.schedule(design):
            row = take(phase=phase, op=op, run=run)
            if phase == "ready":
                pid = row["pid"]
                require(positive_int(pid) and pid not in pids, "expected a fresh process")
                pids.add(pid)
            require(same(row["pid"], pid) and positive_int(row["begin"], end + 1) and
                    positive_int(row["end"], row["begin"] + 1), "invalid process or interval")
            end = row["end"]
            memory(row["before"])
            memory(row["after"])
            result = row["result"]
            outputs.check(phase, op, pid, result)
            if phase not in ("prime", "pair"):
                continue
            sequence += 1
            require(same(result["sequence"], sequence), "wrong sweep sequence")
            for key in samples[2]:
                v = result[key]
                require(isinstance(v, list) and len(v) == 2 and
                        all(positive_int(x, 1 if key == "ns" else 0) for x in v), "invalid native sweep " + key)
            ns = result["ns"]
            require(sum(ns) <= end - row["begin"], "sweep durations exceed wall time")
            if phase == "prime":
                continue
            measured += 1
            first, second = result["tiles"]
            if first == second:
                controls[first].append(ns[1] / ns[0])
                continue
            times = dict(zip(result["tiles"], ns))
            ratio = times[4] / times[2]
            ratios.append(ratio)
            run_ratios.append(ratio)
            by_first[first].append(ratio)
            for slot, tile in enumerate(result["tiles"]):
                for key in samples[tile]:
                    samples[tile][key].append(result[key][slot])
        take(phase="exit", run=run, pid=pid, code=0)
        per_process.append(summary(run_ratios))
    sentinel = object()
    require(next(events, sentinel) is sentinel, "trailing capture events")
    overall = summary(ratios)
    noise = median(abs(r - 1) for values in controls.values() for r in values)
    counters = {str(tile): {key: median(s[key]) for key in ("allocations", "bytes", "gc")} for tile, s in samples.items()}
    checks = dict(median=overall["median"] <= limits["max_median_ratio"],
                  wins=overall["faster"] >= limits["min_faster_pairs"],
                  both_processes=all(x["median"] < 1 for x in per_process),
                  both_orders=all(median(values) < 1 for values in by_first.values()),
                  exceeds_same_kernel_variation=1 - overall["median"] > noise,
                  allocations=counters["4"]["allocations"] <= counters["2"]["allocations"],
                  bytes=counters["4"]["bytes"] <= counters["2"]["bytes"])
    return dict(journal_sha256=probe.sha(path), target=overall, by_process=per_process,
                by_first_tile={str(k): summary(v) for k, v in by_first.items()},
                same_tile_second_over_first={str(k): summary(v) for k, v in controls.items()},
                same_tile_median_absolute_change=noise,
                median_ms_per_sweep={str(k): median(v["ns"])/1e6 for k, v in samples.items()},
                median_per_sweep=counters, evaluated_projections=measured*2*7,
                min_free_percent=min(free), new_swapouts=0, checks=checks, passed=all(checks.values()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    b = subs.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    r = subs.add_parser("run")
    for name in ("snapshot", "builds", "out"):
        r.add_argument(name, type=Path)
    s = subs.add_parser("score")
    s.add_argument("journal", type=Path)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
    else:
        print(json.dumps(score_screen(args.journal), indent=2, allow_nan=False))
