#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compile and collect a real-input two/four-output tile comparison on M4."""

import argparse
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent / "m4-real-down-20261202"
sys.path.insert(0, str(PARENT))
import experiment as parent
from assess_real import assess as assess_parent

probe, down = parent.probe, parent.down
same, replace_once = parent.same_json, parent.replace_once
SPEC_SHA = "c4893224f4b48695ec28ee1ef19a77af577383c8aff322a69ec15042ddca8de7"
SPEC = json.loads((HERE / "protocol.json").read_bytes())
BUILD_SHA = "829f226be8864d78949f5eebd61885573cf0ed7c5b4da258449bebaaa45afca1"

COMMANDS = b'''case "capture-real":
            if fixed != nil {t.Fatal("duplicate capture")}
            var info map[string]any
            fixed, info = captureRealDown(t, ctx, c)
            reply(info)
        case "witness-2", "witness-4":
            if fixed == nil {t.Fatal("capture before witness")}
            tile := 2
            if req.Op == "witness-4" {tile = 4}
            reply(fixed.witness(tile))
        case "2/2", "2/4", "4/2", "4/4":
            if fixed == nil {t.Fatal("capture before replay")}
            var tiles [2]int
            if _, err := fmt.Sscanf(req.Op, "%d/%d", &tiles[0], &tiles[1]); err != nil {t.Fatal(err)}
            reply(fixed.pair(tiles))
        case "seal-real":
            reply(fixed.identities())
        case "quit":'''


def previous():
    journal = PARENT / "events.jsonl"
    if probe.sha(HERE / "protocol.json") != SPEC_SHA or probe.sha(journal) != SPEC["previous_events_sha256"]:
        raise ValueError("study or previous capture changed")
    assess_parent(journal)
    rows = [r for r in map(json.loads, journal.read_bytes().splitlines()) if r.get("process") == 0]
    return {r["event"]: r["result"] for r in rows if r["event"] in ("ready", "prepare", "capture", "seal")}


def build(fixture, out, go):
    previous()
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("unexpected compiler")
    files = down.sources(fixture, SPEC["candidate"])
    runtime = "cmd/monolith/monolith.go"
    files[runtime] = replace_once(files[runtime], b"linearDecodeDown(executor, w.Q, w.G, b.Down, n, sessions)",
                                 b"recordRealDown(executor, w.Q, w.G, b.Down, n, sessions, l)")
    entry = "cmd/monolith/resident_test.go"
    files[entry] = replace_once(files[entry], b"var c *residentCase", b"var fixed *capturedDown\nvar c *residentCase")
    files[entry] = replace_once(files[entry], b'case "quit":', COMMANDS)
    # Reuse the validated capture, sweep and buffer poisoning from the previous trial.
    source = (PARENT / "real_down_test.go.txt").read_bytes()
    old_sources = json.loads((PARENT / "build.json").read_bytes())["sources"]
    if probe.sha(PARENT / "real_down_test.go.txt") != old_sources["cmd/monolith/real_down_test.go"]:
        raise ValueError("capture source differs")
    capture, rest = source.split(b"type realPairDot = ")
    capture = capture.replace(b"q4DownWidePairDot", b"q4DownFourDot")
    capture = replace_once(capture, b"q4DownFourDot = dotQ4FFNPairNEON", b"q4DownFourDot = nil")
    sweep = rest[rest.index(b"func (c *capturedDown) sweep"):rest.index(b"func (c *capturedDown) witness")]
    files["cmd/monolith/real_down_test.go"] = capture + sweep + (HERE / "tile_methods.go.txt").read_bytes()
    manifest = down.compile_files(files, out, go, env)
    manifest.update(revision=SPEC["candidate"], protocol=SPEC_SHA, go=SPEC["go"])
    (out / "build.json").write_text(json.dumps(manifest, indent=2) + "\n")


def header():
    if probe.sha(HERE / "build.json") != BUILD_SHA:
        raise ValueError("unrecognized diagnostic build")
    start, _, _ = parent.golden(SPEC["model"])
    manifest = json.loads((HERE / "build.json").read_bytes())
    return dict(cpu=SPEC["cpu"], system=["Darwin","arm64"], protocol=SPEC_SHA, build=BUILD_SHA,
                binary=manifest["binary"], driver=probe.sha(Path(__file__)), revision=start["revision"],
                files=start["files"], corpus=probe.sha(probe.CORPUS))


def schedule(run):
    yield "ready", "ready"
    yield "prepare", "prepare"
    yield "capture", "capture-real"
    for tile in run["warm"]:
        yield "witness", f"witness-{tile}"
    yield "prime", "/".join(map(str, reversed(run["warm"])))
    for pair in run["pairs"]:
        yield "pair", pair
    yield "seal", "seal-real"
    yield "quit", "quit"


def validate_output(row, old):
    kind, op, pid, value = row["phase"], row["op"], row["pid"], row["result"]
    output = old["capture"]["outputs"]
    if kind in ("ready", "prepare"):
        expected = old[kind]
    elif kind in ("capture", "seal"):
        expected = dict(old[kind], pid=pid)
    elif kind == "witness":
        tile = int(op.split("-")[1])
        boundaries = SPEC["layers"] * SPEC["steps"]
        expected = dict(pid=pid, tile=tile, pair_calls=boundaries * (SPEC["outputs"] // 2) if tile == 2 else 0,
                        four_calls=boundaries * (SPEC["outputs"] // 4) if tile == 4 else 0, outputs=output)
    elif kind in ("prime", "pair"):
        expected = dict(pid=pid, tiles=list(map(int, op.split("/"))), outputs=[output, output])
        value = {k: value.get(k) for k in expected}
    else:
        expected = {"stopped": True}
    if not same(value, expected):
        raise ValueError("wrong identity, routing, model or output bits during " + op)


def collect(snapshot, builds, directory):
    old, info = previous(), header()
    if [platform.system(), platform.machine()] != info["system"] or probe.command(
            "/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != info["cpu"]:
        raise ValueError("native Apple M4 required")
    binary = builds / "resident.test"
    if probe.sha(binary) != info["binary"] or probe.sha(builds / "build.json") != BUILD_SHA:
        raise ValueError("different executable")
    directory.mkdir(parents=True, exist_ok=False)
    with (directory / "events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=directory) as local:
        def emit(**row):
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=log)

        initial = probe.memory()
        emit(phase="start", header=info, memory=initial)

        def guard(current):
            if (current["free_percent"] < SPEC["limits"]["min_free_percent"]
                    or current["swapouts"] != initial["swapouts"]):
                emit(phase="memory_stop", memory=current)
                raise ValueError("host memory outside protocol")
            return current

        guard(initial)
        parent.stage(snapshot, Path(local), info["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=local,
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
        case = dict(sessions=SPEC["sessions"], prefix=SPEC["prefix"], kv=SPEC["kv"])
        for run, design in enumerate(SPEC["runs"]):
            with (directory / f"process-{run}.log").open("xb") as stderr:
                before_load = guard(probe.memory())
                child = probe.Worker(binary, env, stderr)
                try:
                    for phase, op in schedule(design):
                        before = before_load if phase == "ready" else guard(probe.memory())
                        begin = time.monotonic_ns()
                        if phase == "ready":
                            result = child.receive(300)
                        else:
                            result = child.ask(op, case if phase == "prepare" else None, seconds=300)
                        end = time.monotonic_ns()
                        after = probe.memory()
                        row = dict(phase=phase, op=op, run=run, pid=child.proc.pid, before=before, after=after,
                                   begin=begin, end=end, result=result)
                        emit(**row)
                        validate_output(row, old)
                        guard(after)
                    code = child.proc.wait(10)
                    emit(phase="exit", run=run, pid=child.proc.pid, code=code)
                    if code:
                        raise ValueError("native process exit")
                finally:
                    child.stop()
            print(f"Completed real-input crossover {run + 1}.", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    build_cli = sub.add_parser("build")
    build_cli.add_argument("fixture", type=Path)
    build_cli.add_argument("out", type=Path)
    build_cli.add_argument("--go", default="go")
    run_cli = sub.add_parser("run")
    for name in ("snapshot", "builds", "out"):
        run_cli.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    else:
        collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
