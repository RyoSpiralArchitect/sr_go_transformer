#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare ordinary offline Q4 dispatch against the preceding Apple Silicon release."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-20261201"
sys.path.insert(0, str(PRIOR))
from build import PROFILE, probe
from measure import stage

SPEC = json.loads((HERE / "protocol.json").read_bytes())


def golden(model):
    journal = PRIOR / (model + ".jsonl")
    if probe.sha(journal) != SPEC["models"][model]["golden"]:
        raise ValueError("previous release journal changed")
    records = list(map(json.loads, journal.read_bytes().splitlines()))
    warms = {r["sessions"]: r["result"] for r in records if r["event"] == "warm"}
    ready = next(r["result"] for r in records if r["event"] == "ready" and r["arm"] == "B")
    return records[0], ready, warms


def build_all(dest, go):
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("use the frozen Go toolchain")
    builds = {}
    for arm, ref in (("A", SPEC["base"]), ("B", SPEC["candidate"])):
        files = probe.sources({"runtime": ref})
        fixture = str(probe.PACKAGE / "resident_test.go")
        data = files[fixture]
        replacements = [
            (b"head.Rows < 64<<10", b"head.Rows < 32<<10"),
            (b"65,536 outputs", b"32,768 outputs"),
            (
                b"m, plan, err := loadHFModelFormat(ctx, dir, 2048,",
                b'capacity := 2048\n if os.Getenv("MONOLITH_M4_GPT2") == "1" { capacity = 1024 }\n m, plan, err := loadHFModelFormat(ctx, dir, capacity,',
            ),
            (
                b'"routing": attentionProbeRoutes(m)',
                b'"routing": attentionProbeRoutes(m), "q8_output": head.Q8 != nil, "head_shape": []int{head.Rows, head.Cols}, "native_q8": q8NativeHead != nil',
            ),
            (
                b'case "quit":',
                b'case "profile":\n reply(profileDecode(t, ctx, c, req.Sessions, 4))\ncase "quit":',
            ),
        ]
        for previous, current in replacements:
            if data.count(previous) != 1:
                raise ValueError("unexpected resident fixture")
            data = data.replace(previous, current)
        files[fixture] = data
        observer = str(probe.PACKAGE / "attention_probe_test.go")
        mark = b"{b.Gate, b.Up, b.Down} {\n\t\t\tif p.q4Native {"
        if files[observer].count(mark) != 1:
            raise ValueError("unexpected FFN observer")
        files[observer] = files[observer].replace(
            mark, mark.replace(b"if p.q4Native", b"if p != nil && p.q4Native")
        )
        files[str(probe.PACKAGE / "profile_test.go")] = PROFILE.read_bytes()
        work = dest / arm
        (work / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
        for name, content in files.items():
            (work / name).write_bytes(content)
        binary = work / "resident.test"
        subprocess.run(
            [go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
            env=env,
            cwd=work,
            check=True,
        )
        builds[arm] = dict(runtime=ref, sources=probe.digests(files), sha256=probe.sha(binary))
    (dest / "builds.json").write_text(json.dumps(builds, indent=2) + "\n")


def routes(model, arm):
    counts = SPEC["models"][model]
    attention, ffn = (counts["attention"], counts["ffn"]) if arm == "B" else (0, 0)
    return dict(attention=attention, ffn=ffn, total=attention + ffn)


def labels(order, sessions):
    return order if sessions == 1 else order[::-1]


def collect(model, snapshot, builds, out):
    start, ready, warms = golden(model)
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    if (platform.system(), platform.machine(), cpu) != ("Darwin", "arm64", SPEC["cpu"]):
        raise ValueError("unexpected CPU")
    identities = json.loads((builds / "builds.json").read_bytes())
    if identities != json.loads((HERE / "builds.json").read_bytes()):
        raise ValueError("unexpected resident builds")
    for arm in "AB":
        if probe.sha(builds / arm / "resident.test") != identities[arm]["sha256"]:
            raise ValueError("resident binary changed")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=out) as directory:

        def emit(kind, **fields):
            print(json.dumps(dict(event=kind, **fields), separators=(",", ":"), allow_nan=False), file=log)

        initial = probe.memory()

        def memory():
            reading = probe.memory()
            if (
                reading["free_percent"] < SPEC["limits"]["min_free_percent"]
                or reading["swapouts"] != initial["swapouts"]
            ):
                emit("memory_stop", memory=reading)
                raise ValueError("host memory outside the frozen limits")
            return reading

        stage(snapshot, Path(directory), start["files"])
        emit(
            "start",
            model=model,
            cpu=cpu,
            revision=start["revision"],
            files=start["files"],
            protocol=probe.sha(HERE / "protocol.json"),
            builds=probe.sha(builds / "builds.json"),
            memory=initial,
        )
        env = dict(
            probe.isolated_go_environment(),
            MONOLITH_RESIDENT_MODEL=directory,
            MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS),
            MONOLITH_M4_GPT2=str(int(model == "gpt2")),
        )
        for wave, design in enumerate(SPEC["waves"]):
            with ExitStack() as cleanup:
                workers = {}
                for arm in design["load"]:
                    memory()
                    diagnostic = cleanup.enter_context((out / f"{wave}-{arm}.log").open("xb"))
                    worker = probe.Worker(
                        builds / arm / "resident.test",
                        dict(env, MONOLITH_PROFILE_PATH=str(out / arm)),
                        diagnostic,
                    )
                    cleanup.callback(worker.stop)
                    workers[arm] = worker
                    info = worker.receive(300)
                    emit("ready", wave=wave, arm=arm, result=info, memory=memory())
                    if info != dict(ready, routing=routes(model, arm)):
                        raise ValueError("model, prompt, Q8 head or actual Q4 selection differs")
                for n in design["sessions"]:
                    case = dict(sessions=n, prefix=SPEC["prefix"], kv=SPEC["kv"])
                    print(model, wave + 1, n, flush=True)
                    for arm in design["load"]:
                        warm = workers[arm].ask("prepare", case, 300)
                        emit("warm", wave=wave, sessions=n, arm=arm, result=warm, memory=memory())
                        if warm != warms[n]:
                            raise ValueError("checkpoint or warm decode differs from release")
                    for rnd, order in enumerate(design["orders"]):
                        fields = dict(wave=wave, sessions=n, round=rnd)
                        for label in labels(order, n):
                            for repeat in range(SPEC["replays_per_sample"]):
                                sample = workers[label.upper()].ask("decode", case)
                                emit("decode", **fields, label=label, repeat=repeat, result=sample)
                                if sample["Signature"] != warms[n]["decode"]:
                                    raise ValueError("decode differs from release")
                        emit("round_end", **fields, memory=memory())
                # Each wave profiles its last, already-warmed case after all timing.
                if model == "llama32-3b":
                    for arm in design["load"]:
                        signatures = workers[arm].ask("profile", case, 240)
                        if signatures != [warms[n]["decode"]] * 4:
                            raise ValueError("profile output differs")
                        emit("profile", sessions=n, arm=arm, sha256=probe.sha(out / f"{arm}-{n}.pprof"))
                for arm, worker in workers.items():
                    rss = worker.rss_kib()
                    if worker.ask("quit") != {"stopped": True} or worker.proc.wait(10):
                        raise ValueError("unclean exit")
                    emit("stopped", wave=wave, arm=arm, rss_kib=rss)
        emit("complete", memory=memory())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("output", type=Path)
    b.add_argument("--go", default="go")
    run = sub.add_parser("run")
    run.add_argument("model", choices=SPEC["models"])
    for name in ("snapshot", "builds", "output"):
        run.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.action == "build":
        build_all(args.output.resolve(), args.go)
    else:
        collect(args.model, args.snapshot.resolve(), args.builds.resolve(), args.output.resolve())
