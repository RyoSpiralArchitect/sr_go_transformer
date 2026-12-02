#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and run the same-process M4 Down replay on the pinned Llama snapshot."""

import argparse
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-q4-down-20261202"
sys.path.insert(0, str(PREVIOUS))
import down
from kernels import replay_witness
from trial import golden, replace_once, same_json, stage

probe = down.probe
SPEC_SHA = "8d3f544dd701e422880174fba767b0431ad1ba7989beec24cbf53b4aadd108f6"
SPEC = json.loads((HERE / "protocol.json").read_bytes())

COMMANDS = b'''case "capture-real":
            if fixed != nil { t.Fatal("duplicate capture") }
            var result map[string]any
            fixed, result = captureRealDown(t, ctx, c)
            reply(result)
        case "witness8", "witness16":
            if fixed == nil { t.Fatal("capture before witness") }
            width := 8
            if req.Op == "witness16" { width = 16 }
            reply(fixed.witness(width))
        case "8/8", "8/16", "16/8", "16/16":
            if fixed == nil { t.Fatal("capture before timing") }
            var widths [2]int
            if _, err := fmt.Sscanf(req.Op, "%d/%d", &widths[0], &widths[1]); err != nil { t.Fatal(err) }
            reply(fixed.pair(widths))
        case "seal-real":
            if fixed == nil { t.Fatal("capture before seal") }
            reply(fixed.identities())
        case "quit":'''


def design():
    down.design()
    if probe.sha(HERE / "protocol.json") != SPEC_SHA:
        raise ValueError("unexpected protocol")
    if probe.sha(probe.CORPUS) != SPEC["corpus_sha256"]:
        raise ValueError("unexpected corpus")
    journal = PREVIOUS / "witness.jsonl"
    if probe.sha(journal) != SPEC["parent_witness_sha256"]:
        raise ValueError("unexpected parent witness")
    replay_witness(journal)
    records = map(json.loads, journal.read_bytes().splitlines())
    return next(r for r in records if r["arm"] == "B" and r["sessions"] == SPEC["sessions"])


def build(fixture, out, go):
    design()
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("unexpected Go toolchain")
    files = down.sources(fixture, SPEC["candidate"])
    prior = json.loads((PREVIOUS / "builds.json").read_bytes())["B"]
    if probe.digests(files) != prior["sources"]:
        raise ValueError("candidate production and resident fixture differ from the prior study")
    model = "cmd/monolith/monolith.go"
    call = b"linearDecodeDown(executor, w.Q, w.G, b.Down, n, sessions)"
    files[model] = replace_once(files[model], call, b"recordRealDown(executor, w.Q, w.G, b.Down, n, sessions, l)")
    entry = "cmd/monolith/resident_test.go"
    files[entry] = replace_once(files[entry], b"var c *residentCase", b"var fixed *capturedDown\nvar c *residentCase")
    files[entry] = replace_once(files[entry], b'case "quit":', COMMANDS)
    files["cmd/monolith/real_down_test.go"] = (HERE / "real_down_test.go.txt").read_bytes()
    identity = down.compile_files(files, out, go, env)
    identity.update(go=SPEC["go"], candidate=SPEC["candidate"], protocol=SPEC_SHA)
    (out / "build.json").write_text(json.dumps(identity, indent=2) + "\n")


def header():
    if probe.sha(HERE / "build.json") != "64ee1394861ed6f763d3651275e89574072074bbc62f7da9bbd2295b6d41c95a":
        raise ValueError("unexpected diagnostic executable manifest")
    start, _, _ = golden(SPEC["model"])
    return dict(cpu=SPEC["cpu"], host=["Darwin", "arm64"], protocol=SPEC_SHA,
                build=probe.sha(HERE / "build.json"), binary=json.loads((HERE / "build.json").read_bytes())["binary"],
                runner=probe.sha(Path(__file__)), revision=start["revision"], files=start["files"],
                corpus=SPEC["corpus_sha256"])


def collect(snapshot, builds, out):
    witness = design()
    info = header()
    binary = builds / "resident.test"
    if probe.sha(builds / "build.json") != info["build"] or probe.sha(binary) != info["binary"]:
        raise ValueError("unexpected build identity")
    if [platform.system(), platform.machine()] != info["host"] or probe.command(
            "/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") != info["cpu"]:
        raise ValueError("requires native Apple M4")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as stage_dir:
        def emit(event, **fields):
            print(json.dumps(dict(event=event, **fields), separators=(",", ":"), allow_nan=False), file=journal)

        initial = probe.memory()
        emit("start", **info, memory=initial)

        def check_memory(current):
            if (current["free_percent"] < SPEC["limits"]["min_free_percent"] or
                    current["swapouts"] - initial["swapouts"] > SPEC["limits"]["max_new_swapouts"]):
                emit("memory_stop", memory=current)
                raise ValueError("host memory outside protocol")
            return current

        def memory():
            return check_memory(probe.memory())

        check_memory(initial)
        stage(snapshot, Path(stage_dir), info["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=stage_dir,
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
        for index, run in enumerate(SPEC["runs"]):
            with (out / f"process-{index}.log").open("xb") as diagnostic:
                emit("before_load", process=index, memory=memory())
                child = probe.Worker(binary, env, diagnostic)
                pid = child.proc.pid

                def record(event, fn, **fields):
                    begin = time.monotonic_ns()
                    result = fn()
                    end = time.monotonic_ns()
                    emit(event, process=index, pid=pid, begin=begin, end=end, result=result, **fields)
                    return result

                try:
                    ready = record("ready", lambda: child.receive(300))
                    if not same_json(ready, witness["ready"]):
                        raise ValueError("wrong resident model or worker configuration")
                    case = dict(sessions=SPEC["sessions"], prefix=SPEC["prefix"], kv=SPEC["kv"])
                    warm = record("prepare", lambda: child.ask("prepare", case, 300))
                    if not same_json(warm, witness["warm"]):
                        raise ValueError("prefix or greedy decode differs")
                    corpus = record("capture", lambda: child.ask("capture-real", seconds=180))
                    expected = witness["witness"]
                    if not all(same_json(corpus[k], expected[k]) for k in ("inputs", "outputs", "boundaries", "signature")):
                        raise ValueError("actual Down capture differs from the previous model witness")
                    for width in run["warm"]:
                        observed = record("witness", lambda: child.ask("witness" + str(width)))
                        if observed["calls"] != 301056 or observed["outputs"] != expected["outputs"]:
                            raise ValueError("wrong live kernel count or projection bits")
                    prime = "/".join(map(str, reversed(run["warm"])))
                    for step, pair in enumerate([prime, *run["pairs"]]):
                        emit("before_pair", process=index, memory=memory())
                        observed = record("prime" if step == 0 else "pair", lambda: child.ask(pair), order=pair)
                        if observed["outputs"] != [expected["outputs"]] * 2:
                            raise ValueError("a replayed projection differs from the model output")
                        emit("after_pair", process=index, memory=memory())
                    record("seal", lambda: child.ask("seal-real"))
                    rss = child.rss_kib()
                    stopped = record("quit", lambda: child.ask("quit"), rss_kib=rss)
                    if stopped != {"stopped": True} or child.proc.wait(10):
                        raise ValueError("unclean native process exit")
                    emit("exit", process=index, pid=pid, code=child.proc.returncode, memory=memory())
                    print(f"Completed process {index + 1} with {len(run['pairs'])} pairs.", flush=True)
                finally:
                    child.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    compiler = sub.add_parser("build")
    compiler.add_argument("fixture", type=Path)
    compiler.add_argument("builds", type=Path)
    compiler.add_argument("--go", default="go")
    run = sub.add_parser("run")
    for key in ("snapshot", "builds", "output"):
        run.add_argument(key, type=Path)
    args = parser.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.builds.resolve(), args.go)
    else:
        collect(args.snapshot.resolve(), args.builds.resolve(), args.output.resolve())
