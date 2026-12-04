#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Recreate the single-client HTTP request history with pinned binaries."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import platform
from statistics import median
from tempfile import TemporaryDirectory
from threading import Barrier
import time

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-qwen-http8-20261204"
spec = importlib.util.spec_from_file_location("qwen_http8", PRIOR / "stream8.py")
stream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stream)
http, probe, require = stream.http, stream.probe, stream.require
A = "A"
# Primer length, physical launch order, measured request order.
WAVES = ((128, "ARB", "BRA"), (4096, "BA", "BA"),
         (128, "BRA", "ARB"), (4096, "AB", "AB"))
METRICS = ("ttft", "first_to_fourth", "first_to_eighth")


def freeze_expected():
    return dict(study=stream.freeze_expected(), schedule=WAVES,
                history_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                reference_sha256=sha256((PRIOR / "controls/result.json").read_bytes()).hexdigest())


def groups(primer, order):
    for label in sorted(order):
        yield "warm", label, 8
    # Each resident serves its primer immediately before the measured request.
    for label in order:
        yield "primer", label, primer
        yield "timed", label, 1024


def run(snapshot, builds, out):
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), cpu) == ("Darwin", "arm64", "Apple M4"), "requires Apple M4")
    http.inputs = stream.inputs
    freeze = freeze_expected()
    require(http.prepare_freeze(builds) == freeze["study"], "wrong executable or settings")
    out.mkdir()
    http.write_new(out / "freeze.json", freeze)
    with (out / "history.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=out) as temp:
        initial = probe.memory()

        def emit(event, **fields):
            memory = probe.memory()
            row = dict(event=event, time_ns=time.monotonic_ns(), memory=memory, **fields)
            print(json.dumps(row, separators=(",", ":")), file=log)
            require(memory["free_percent"] >= 30 and memory["swapouts"] == initial["swapouts"],
                    "memory guard failed")
            return row

        emit("start", freeze=probe.sha(out / "freeze.json"), initial=initial)
        model = Path(temp)
        http.stage(snapshot, model, http.MODEL["files"])
        for wave, (primer, launch, order) in enumerate(WAVES):
            with ExitStack() as cleanup:
                residents = {}
                for label in launch:
                    binary = "A" if label == "R" else label
                    process, port, health = http.server(cleanup, out, label, builds / binary / "monolith", model, wave)
                    residents[label] = process, port
                    emit("ready", wave=wave, label=label, pid=process.pid, health=health)
                for event, label, length in groups(primer, order):
                    process, port = residents[label]
                    before = http.health(port)
                    try:
                        reply = stream.post(port, length, 0, Barrier(1))
                    except Exception as exc:
                        emit("failed", wave=wave, label=label, length=length, error=str(exc))
                        raise
                    row = emit(event, wave=wave, label=label, length=length, sessions=1, pid=process.pid,
                               before=before, after=http.health(port), responses=[reply])
                    stream.check_group(row)
                    require_parity(row, outputs())
                    if event == "timed":
                        print(f"history wave {wave+1}/4 {label} after {primer} complete", flush=True)
                for label in reversed(launch):
                    process, port = residents[label]
                    health = http.health(port)
                    emit("stopped", wave=wave, label=label, pid=process.pid, health=health, code=http.stop(process))
        emit("complete")


def outputs():
    return json.loads((PRIOR / "controls/result.json").read_bytes())["outputs"]


def require_parity(row, expected):
    response = row["responses"][0]
    require({k: response[k] for k in ("tokens", "done")} == expected[f"{row['length']}:0"],
            "streamed or terminal response differs from #111")


def timings(response):
    first, *other = response["token_ns"]
    return dict(ttft=first-response["begin"], first_to_fourth=other[2]-first,
                first_to_eighth=other[-1]-first, gaps=[b-a for a,b in zip(response["token_ns"], other)])


def score(out):
    freeze_path = out / "freeze.json"
    require(json.loads(freeze_path.read_bytes()) == json.loads(json.dumps(freeze_expected())), "frozen inputs changed")
    journal = out / "history.jsonl"
    rows = iter(map(json.loads, journal.read_bytes().splitlines()))
    clock = 0
    memory = []

    def take(event, **fields):
        nonlocal clock
        row = next(rows, None)
        require(row and row["event"] == event and
                all(row[key] == value for key,value in fields.items()) and
                type(row["time_ns"]) is int and row["time_ns"] > clock, f"unexpected {event} {fields}")
        clock = row["time_ns"]
        memory.append(row["memory"])
        return row

    start = take("start", freeze=probe.sha(freeze_path))
    memory.append(start["initial"])
    seen = set()
    observations, expected = [], outputs()
    for wave, (primer, launch, order) in enumerate(WAVES):
        pids, idle, results = {}, {}, {}
        for label in launch:
            row = take("ready", wave=wave, label=label)
            stats = http.check_idle(row["health"])
            require(row["pid"] > 0 and row["pid"] not in seen and stats["ticks"] == 0, "not a fresh resident")
            pids[label] = row["pid"]
            idle[label] = row["health"]
            seen.add(row["pid"])
        for event, label, length in groups(primer, order):
            before = clock
            row = take(event, wave=wave, label=label, length=length, sessions=1, pid=pids[label])
            require(idle[label] == row["before"], "unexpected engine work before request")
            stream.check_group(row)
            require_parity(row, expected)
            reply = row["responses"][0]
            require(before < reply["begin"] < reply["end"] <= row["time_ns"], "overlapping request")
            idle[label] = row["after"]
            if event == "timed":
                results[label] = timings(reply)
        for label in reversed(launch):
            take("stopped", wave=wave, label=label, pid=pids[label], health=idle[label], code=0)
        observations.append(dict(wave=wave, primer=primer, launch=launch, order=order, arms=results))
    finish = take("complete")
    require(next(rows, None) is None, "extra events")
    require(all(30 <= m["free_percent"] <= 100 and m["swapouts"] == start["initial"]["swapouts"]
                for m in memory), "memory guard failed")
    ratios = {}
    for primer in (128,4096):
        matched = [r["arms"] for r in observations if r["primer"] == primer]
        ratios[str(primer)] = {}
        for numerator in ("B", "R"):
            pairs = [pair for pair in matched if numerator in pair]
            if pairs:
                ratios[str(primer)][numerator] = {
                    metric: dict(pairs=[str(x) for x in values], median=str(median(values)))
                    for metric in METRICS
                    for values in [[Fraction(pair[numerator][metric], pair[A][metric]) for pair in pairs]]
                }
    return dict(outputs_match_http8=True, start_ns=start["time_ns"], end_ns=finish["time_ns"],
                journal_sha256=probe.sha(journal), min_free_percent=min(m["free_percent"] for m in memory),
                swapouts_delta=0, observations=observations, ratios=ratios)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    live, replay = actions.add_parser("run"), actions.add_parser("score")
    live.add_argument("snapshot", type=Path)
    live.add_argument("builds", type=Path)
    live.add_argument("out", type=Path)
    replay.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.action == "run":
        run(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
    else:
        print(json.dumps(score(args.out.resolve()), indent=2))
