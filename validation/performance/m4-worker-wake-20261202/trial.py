#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and exercise the single-row owner-participation candidate on Apple M4."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-q4-dot-20261202"
sys.path.insert(0, str(PREVIOUS))
from study import probe, stage

SPEC = json.loads((HERE / "protocol.json").read_bytes())


def golden(model):
    journal = PREVIOUS / (model + ".jsonl")
    if probe.sha(journal) != SPEC["models"][model]:
        raise ValueError("previous release journal changed")
    rows = list(map(json.loads, journal.read_bytes().splitlines()))
    ready = next(r["result"] for r in rows if r["event"] == "ready" and r["arm"] == "B")
    warm = {r["sessions"]: r["result"] for r in rows if r["event"] == "warm" and r["arm"] == "B"}
    return rows[0], ready, warm


def same_json(observed, expected):
    # Canonical JSON preserves booleans, integers and float encodings in receipts.
    return json.dumps(observed, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False
    )


def replace_once(data, before, after):
    if data.count(before) != 1:
        raise ValueError(f"unexpected fixture marker {before!r}")
    return data.replace(before, after)


def instrument(files, arm):
    fixture = "cmd/monolith/resident_test.go"
    marker = b'case "quit":'
    files[fixture] = replace_once(
        files[fixture], marker, b'case "observe":\nreply(observeReplay(t,ctx,c,req.Sessions))\n' + marker
    )
    files["cmd/monolith/observe_test.go"] = (HERE / "observe.go.txt").read_bytes()
    src = "cmd/monolith/monolith.go"
    count = b"workers" if arm == "A" else b"queued"
    send = b"for w := 0; w < " + count + b"; w++ {\n\t\te.jobs <- kernelJob"
    recv = b"\t\t<-e.completed\n\t}\n}"
    files[src] = replace_once(files[src], send, b"sent, received := 0, 0\n\t" + send)
    files[src] = replace_once(
        files[src],
        b"hi: n * (w + 1) / workers, fn: fn}\n\t}",
        b"hi: n * (w + 1) / workers, fn: fn}\n\t\tsent++\n\t}",
    )
    files[src] = replace_once(
        files[src], recv, b"\t\t<-e.completed\n\t\treceived++\n\t}\n\tobserveDispatch(e,n,sent,received)\n}"
    )


def build(fixture, out, go):
    original = json.loads((PREVIOUS / "builds.json").read_bytes())["B"]
    files = {key: (fixture / key).read_bytes() for key in original["sources"]}
    if probe.digests(files) != original["sources"]:
        raise ValueError("supply the archived #94 candidate fixture directory")
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("unexpected Go version")
    builds = {}
    for arm, revision in (("A", SPEC["base"]), ("B", SPEC["candidate"])):
        prod = probe.sources({"runtime": revision})
        for key in files:
            if not key.endswith("_test.go"):
                files[key] = prod[key]
        for diagnostic in (False, True):
            key = arm + ("-trace" if diagnostic else "")
            stage_files = files.copy()
            if diagnostic:
                instrument(stage_files, arm)
            work = out / key
            (work / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
            for name, data in stage_files.items():
                (work / name).write_bytes(data)
            binary = work / "resident.test"
            subprocess.run(
                [go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                cwd=work,
                env=env,
                check=True,
            )
            builds[key] = dict(
                revision=revision, binary=probe.sha(binary), sources=probe.digests(stage_files)
            )
    if builds["A"]["binary"] != original["sha256"]:
        raise ValueError("reference binary differs from the preceding release")
    (out / "builds.json").write_text(json.dumps(builds, indent=2) + "\n")


def run(model, snapshot, builds, out, diagnostic, *, archive=HERE, candidate_executor_bytes=None):
    if diagnostic and model != "llama32-3b":
        raise ValueError(
            "the frozen wake trace covers Llama only; GPT-2 role names require a different observer"
        )
    if (
        platform.system(),
        platform.machine(),
        probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"),
    ) != ("Darwin", "arm64", SPEC["cpu"]):
        raise ValueError("requires the protocol host")
    manifest = json.loads((builds / "builds.json").read_bytes())
    if manifest != json.loads((archive / "builds.json").read_bytes()):
        raise ValueError("unexpected binaries")
    start, ready, warms = golden(model)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=out) as folder:

        def emit(ev, **fields):
            print(json.dumps(dict(event=ev, **fields), separators=(",", ":"), allow_nan=False), file=log)

        initial = probe.memory()
        if initial["free_percent"] < SPEC["decision"]["min_free_percent"]:
            emit("memory_stop", phase="before_staging", memory=initial)
            raise ValueError("insufficient free memory before staging")

        def memory():
            m = probe.memory()
            if (
                m["free_percent"] < SPEC["decision"]["min_free_percent"]
                or m["swapouts"] != initial["swapouts"]
            ):
                emit("memory_stop", memory=m)
                raise ValueError("memory outside the protocol limits")
            return m

        stage(snapshot, Path(folder), start["files"])
        emit(
            "start",
            model=model,
            diagnostic=diagnostic,
            cpu=SPEC["cpu"],
            revision=start["revision"],
            files=start["files"],
            protocol=probe.sha(archive / "protocol.json"),
            builds=probe.sha(archive / "builds.json"),
            memory=initial,
        )
        env = dict(
            probe.isolated_go_environment(),
            MONOLITH_RESIDENT_MODEL=folder,
            MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS),
            MONOLITH_M4_GPT2=str(int(model == "gpt2")),
        )
        waves = SPEC["waves"][:1] if diagnostic else SPEC["waves"]
        for wave, design in enumerate(waves):
            with ExitStack() as cleanup:
                workers = {}
                for arm in design["load"]:
                    memory()
                    label = arm + ("-trace" if diagnostic else "")
                    binary = builds / label / "resident.test"
                    if probe.sha(binary) != manifest[label]["binary"]:
                        raise ValueError("executable changed")
                    logfile = cleanup.enter_context((out / f"{wave}-{arm}.log").open("xb"))
                    worker = probe.Worker(binary, dict(env, MONOLITH_TRACE_PREFIX=str(out / arm)), logfile)
                    cleanup.callback(worker.stop)
                    workers[arm] = worker
                    info = worker.receive(300)
                    emit("ready", wave=wave, arm=arm, result=info, memory=memory())
                    expected = ready
                    if arm == "B" and candidate_executor_bytes is not None:
                        expected = dict(ready, executor_bytes=candidate_executor_bytes)
                    if not same_json(info, expected):
                        raise ValueError("runtime geometry, routing or fixture changed")
                for n in design["sessions"]:
                    case = dict(sessions=n, prefix=SPEC["prefix"], kv=SPEC["kv"])
                    print(model, "trace" if diagnostic else "timed", wave, n, flush=True)
                    for arm in design["load"]:
                        warm = workers[arm].ask("prepare", case, 300)
                        emit("warm", wave=wave, sessions=n, arm=arm, result=warm, memory=memory())
                        if not same_json(warm, warms[n]):
                            raise ValueError("warm signature differs")
                    if diagnostic:
                        for arm in design["load"]:
                            value = workers[arm].ask("observe", case, 180)
                            emit(
                                "trace",
                                arm=arm,
                                sessions=n,
                                result=value,
                                sha256=probe.sha(out / f"{arm}-{n}.trace"),
                            )
                            if not same_json(value, warms[n]["decode"]):
                                raise ValueError("diagnostic output differs")
                        continue
                    for rnd, order in enumerate(design["orders"]):
                        fields = dict(wave=wave, sessions=n, round=rnd)
                        for label in order if n == 1 else order[::-1]:
                            for repeat in range(SPEC["replays_per_sample"]):
                                sample = workers[label.upper()].ask("decode", case)
                                emit("decode", label=label, repeat=repeat, **fields, result=sample)
                                if not same_json(sample["Signature"], warms[n]["decode"]):
                                    raise ValueError("decode signature differs")
                        emit("round_end", **fields, memory=memory())
                for arm, worker in workers.items():
                    rss = worker.rss_kib()
                    if worker.ask("quit") != {"stopped": True} or worker.proc.wait(10):
                        raise ValueError("unclean worker exit")
                    emit("stopped", wave=wave, arm=arm, rss_kib=rss)
        emit("complete", memory=memory())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    r = sub.add_parser("run")
    r.add_argument("model", choices=SPEC["models"])
    for name in ("snapshot", "builds", "out"):
        r.add_argument(name, type=Path)
    r.add_argument("--trace", action="store_true")
    a = cli.parse_args()
    if a.action == "build":
        build(a.fixture.resolve(), a.out.resolve(), a.go)
    else:
        run(a.model, a.snapshot.resolve(), a.builds.resolve(), a.out.resolve(), a.trace)
