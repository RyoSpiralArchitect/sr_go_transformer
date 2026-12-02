#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and compare the compact FFN candidate on the pinned M4 protocols."""

import argparse
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-down-four-outputs-20261202"
sys.path.insert(0, str(PREVIOUS))
import measure_tiles as tiles
from assess_tiles import assess_crossover, require
from ordinary import assess_blocks

probe, down = tiles.probe, tiles.down
SPEC = json.loads((HERE / "protocol.json").read_bytes())
MODEL = tiles.SPEC["model"]


def write_json(path, value):
    with path.open("x") as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False) + "\n")


def expected_capture():
    down.design()
    require(probe.sha(PREVIOUS / "protocol.json") == SPEC["projection_protocol"] == tiles.SPEC_SHA and
            probe.sha(down.HERE / "protocol.json") == SPEC["ordinary_protocol"] == down.SPEC_SHA,
            "supplied protocol differs from the frozen schedules")
    old = tiles.previous()
    _, ready, _ = tiles.parent.golden(MODEL)
    require(tiles.same(ready, dict(old["ready"], executor_bytes=SPEC["executor_bytes"])),
            "compact reference geometry differs")
    return dict(old, ready=ready)


def build(fixture, out, go):
    expected_capture()
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == tiles.SPEC["go"], "wrong compiler")
    out.mkdir(parents=True, exist_ok=False)
    manifests = {}
    for arm, revision in (("A", SPEC["release"]), ("B", SPEC["candidate"])):
        files = down.sources(fixture, revision)
        manifests[arm] = dict(revision=revision, **down.compile_files(files, out / arm, go, env))
    historical = json.loads((PREVIOUS / "builds.json").read_bytes())["A"]
    require(all(manifests["A"][key] == historical[key] for key in ("sources", "binary")),
            "reference build changed")
    write_json(out / "builds.json", manifests)

    runtime = "cmd/monolith/monolith.go"
    files[runtime] = tiles.replace_once(files[runtime], b"linearDecodeFFN(executor, w.Q, w.G, b.Down, n, sessions)",
                                        b"recordRealDown(executor, w.Q, w.G, b.Down, n, sessions, l)")
    entry = "cmd/monolith/resident_test.go"
    files[entry] = tiles.replace_once(files[entry], b"var c *residentCase",
                                      b"var fixed *capturedDown\nvar c *residentCase")
    files[entry] = tiles.replace_once(files[entry], b'case "quit":', tiles.COMMANDS)
    source = (tiles.PARENT / "real_down_test.go.txt").read_bytes()
    capture, rest = source.split(b"type realPairDot = ")
    capture = capture.replace(b"q4DownWidePairDot", b"q4DownFourDot")
    capture = tiles.replace_once(capture, b"q4DownFourDot = dotQ4FFNPairNEON", b"q4DownFourDot = nil")
    sweep = rest[rest.index(b"func (c *capturedDown) sweep"):rest.index(b"func (c *capturedDown) witness")]
    replay = "cmd/monolith/real_down_test.go"
    files[replay] = capture + sweep + (PREVIOUS / "tile_methods.go.txt").read_bytes()
    hashes = probe.digests(files)
    previous = json.loads((PREVIOUS / "build.json").read_bytes())["sources"]
    require(all(hashes[k] == previous[k] for k in (entry, replay)), "diagnostic harness differs")
    # Use the same observer and switch as #98 against the renamed production FFN entry points.
    for old, new in ((b"linearDecodeDown", b"linearDecodeFFN"), (b"q4DownFourDot", b"q4FFNFourDot"),
                     (b"dotQ4DownFourNEON", b"dotQ4FFNFourNEON")):
        require(old in files[replay], "unknown diagnostic fixture")
        files[replay] = files[replay].replace(old, new)
    manifest = down.compile_files(files, out / "screen", go, env)
    manifest.update(revision=SPEC["candidate"], protocol=probe.sha(HERE / "protocol.json"), go=tiles.SPEC["go"])
    write_json(out / "screen" / "build.json", manifest)


def header():
    pins = json.loads((HERE / "pins.json").read_bytes())
    for key in ("protocol", "build", "builds"):
        require(probe.sha(HERE / (key + ".json")) == pins[key], "pinned " + key + " differs")
    compiled = json.loads((HERE / "build.json").read_bytes())
    ordinary = json.loads((HERE / "builds.json").read_bytes())
    require(compiled["revision"] == SPEC["candidate"] and compiled["protocol"] == pins["protocol"] and
            ordinary["A"]["revision"] == SPEC["release"] and ordinary["B"]["revision"] == SPEC["candidate"],
            "wrong candidate or release")
    start, _, _ = tiles.parent.golden(MODEL)
    return dict(cpu=tiles.SPEC["cpu"], system=["Darwin", "arm64"], protocol=pins["protocol"],
                build=pins["build"], binary=compiled["binary"], driver=probe.sha(Path(__file__)),
                revision=start["revision"], files=start["files"], corpus=probe.sha(probe.CORPUS))


def screen(snapshot, builds, out):
    old, info = expected_capture(), header()
    require([platform.system(), platform.machine()] == info["system"] and
            probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == info["cpu"],
            "native Apple M4 required")
    binary = builds / "screen" / "resident.test"
    require(probe.sha(binary) == info["binary"] and probe.sha(binary.parent / "build.json") == info["build"],
            "wrong projection binary")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=out) as local:
        def emit(**row):
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=log)

        initial = probe.memory()
        emit(phase="start", header=info, memory=initial)

        def guard(m):
            if m["free_percent"] < tiles.SPEC["limits"]["min_free_percent"] or m["swapouts"] != initial["swapouts"]:
                emit(phase="memory_stop", memory=m)
                raise ValueError("memory outside protocol")
            return m

        guard(initial)
        tiles.parent.stage(snapshot, Path(local), info["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=local,
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
        case = {k: tiles.SPEC[k] for k in ("sessions", "prefix", "kv")}
        for run, design in enumerate(tiles.SPEC["runs"]):
            with (out / f"process-{run}.log").open("xb") as stderr:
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
                        row = dict(phase=phase, op=op, run=run, pid=child.proc.pid, begin=begin, end=end,
                                   before=before, after=after, result=result)
                        emit(**row)
                        tiles.validate_output(row, old)
                        guard(after)
                    code = child.proc.wait(10)
                    emit(phase="exit", run=run, pid=child.proc.pid, code=code)
                    require(code == 0, "unclean diagnostic exit")
                finally:
                    child.stop()
            print("completed projection process", run + 1, flush=True)


def score_screen(path):
    return assess_crossover(path, expected_capture(), header(), tiles.SPEC)


def qualified_screen(path):
    result = score_screen(path)
    require(result["passed"], "projection gate failed")
    return result["journal_sha256"]


def run(models, builds, out, screen_journal):
    signature = qualified_screen(screen_journal)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "collection.jsonl").open("x", buffering=1) as ledger:
        for name, model in down.SPEC["order"]:
            begin = time.monotonic_ns()
            down.run(model, models[model], builds, out / name, False, archive=HERE,
                     candidate_executor_bytes=SPEC["executor_bytes"])
            end = time.monotonic_ns()
            stamp = dict(block=name, begin=begin, end=end, screen=signature, sha256=probe.sha(down.journal_path(out, name)))
            print(json.dumps(stamp), file=ledger)


def score_ordinary(directory, screen_journal):
    signature = qualified_screen(screen_journal)
    for stamp in map(json.loads, (directory / "collection.jsonl").read_bytes().splitlines()):
        require(stamp.get("screen") == signature, "ordinary block references a different projection screen")
    pins = json.loads((HERE / "pins.json").read_bytes())
    return assess_blocks(directory, HERE, pins["protocol"], pins["builds"], SPEC["executor_bytes"])


def decision(directory, screen_journal, witness_journal):
    from ffn_witness import verify

    projection = score_screen(screen_journal)
    require(projection["passed"], "projection gate failed")
    ordinary = score_ordinary(directory, screen_journal)
    require(verify(witness_journal)["passed"], "live FFN witness failed")
    return dict(screen=projection["journal_sha256"], ordinary_passed=ordinary["passed"],
                ffn_witness=probe.sha(witness_journal), adopt=ordinary["passed"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    for action, names in {
        "build": ["fixture", "out"], "screen": ["llama", "builds", "out"], "score-screen": ["journal"],
        "run": ["llama", "qwen", "gpt", "builds", "out"], "score-ordinary": ["directory"], "decision": ["directory"],
    }.items():
        p = sub.add_parser(action)
        for name in names:
            p.add_argument(name, type=Path)
        if action == "build":
            p.add_argument("--go", default="go")
        if action == "decision":
            p.add_argument("--witness", type=Path, required=True)
        if action in ("run", "score-ordinary", "decision"):
            p.add_argument("--screen", type=Path, required=True)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "screen":
        screen(args.llama.resolve(), args.builds.resolve(), args.out.resolve())
    elif args.action == "run":
        run(dict(zip(("llama32-3b", "qwen25", "gpt2"), (args.llama, args.qwen, args.gpt))),
            args.builds.resolve(), args.out.resolve(), args.screen.resolve())
    else:
        if args.action == "score-screen":
            result = score_screen(args.journal)
        elif args.action == "score-ordinary":
            result = score_ordinary(args.directory, args.screen)
        else:
            result = decision(args.directory, args.screen, args.witness)
        print(json.dumps(result, indent=2, allow_nan=False))
