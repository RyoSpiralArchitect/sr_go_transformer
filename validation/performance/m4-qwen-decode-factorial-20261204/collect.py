#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the archived Qwen KV in fresh, counterbalanced M4 resident groups."""
import argparse
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import platform
import shutil
import tempfile
import time

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-qwen-decode-control-20261204" / "samekv"
spec = importlib.util.spec_from_file_location("qwen_fixed_kv", PREVIOUS / "collect.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
prior, probe, require = base.prior, base.probe, base.require
P = json.loads((HERE / "protocol.json").read_bytes())
IDS = ("A0", "A1", "C")
SESSIONS, PREFIX = P["sessions"], P["prefix"]


def inputs():
    paths = (HERE / "protocol.json", Path(__file__), PREVIOUS / "collect.py",
             PREVIOUS / "result.json", PREVIOUS / "samekv.jsonl")
    return {**base.inputs(), **{str(p.relative_to(base.ROOT)): probe.sha(p) for p in paths}}


def snapshot_sha():
    archived = json.loads((PREVIOUS / "result.json").read_bytes())
    return archived["cells"][f"{PREFIX}x{SESSIONS}"]["snapshot_sha256"]


def blocks():
    order_bits = P["order_bits"]
    require(len(order_bits) == 8 and len({tuple(b) for b in order_bits}) == 8
            and all(len(b) == 3 and set(b) <= {0, 1} for b in order_bits),
            "expected full three-factor schedule")
    for opening, timing, grouped in order_bits:
        launch = list(IDS[::1 if opening == 0 else -1])
        measure = ["A0", "C"][::1 if timing == 0 else -1]
        tile = ["control-tile", "post"][::1 if grouped == 0 else -1]
        keys = ["common", "placebo"][::1 if opening ^ timing ^ grouped == 0 else -1]
        yield dict(launch=launch, measure=measure, tile=tile, contrasts=keys + ["tile"])


def contrasts(block):
    for key in block["contrasts"]:
        if key == "tile":
            for mode in block["tile"]:
                yield key, "C", mode
        else:
            for label in block["measure"]:
                if key == "placebo" and label == "C":
                    label = "A1"
                yield key, label, "control-tile"


def check_builds(folder):
    digests = {}
    for arm in "AC":
        name = arm + ".json"
        manifest = folder / name
        require(manifest.read_bytes() == (PREVIOUS / name).read_bytes(), "wrong historical build manifest")
        digests[arm] = probe.sha(manifest)
    return digests


def collect(snapshot, builds, out):
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), cpu) == ("Darwin", "arm64", "Apple M4"),
            "requires Apple M4")
    manifests = check_builds(builds)
    for arm in "AC":
        record = json.loads((builds / f"{arm}.json").read_bytes())
        require(probe.sha(builds / arm / "resident") == record["binary_sha256"],
                "wrong historical executable")
    endpoint, signature, prompt = base.anchor(SESSIONS, PREFIX)
    out.mkdir(parents=False)
    for arm in "AC":
        shutil.copyfile(builds / f"{arm}.json", out / f"{arm}.json")
    pages = out / "snapshots"
    pages.mkdir()

    with (out / "trials.jsonl").open("x", buffering=1) as journal, tempfile.TemporaryDirectory(dir=out) as tmp:
        initial = probe.memory()

        def emit(event, **fields):
            memory = probe.memory()
            print(json.dumps(dict(event=event, clock=time.monotonic_ns(), memory=memory, **fields),
                             separators=(",", ":"), allow_nan=False), file=journal)
            require(memory["free_percent"] >= 30 and memory["swapouts"] == initial["swapouts"],
                    "memory guard failed")

        emit("start", inputs=inputs(), model=prior.MODEL["files"], go=prior.VERSION,
             cpu=cpu, manifests=manifests)
        model = Path(tmp)
        prior.stage(snapshot, model, prior.MODEL["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=str(model),
                   MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS), MONOLITH_FIXED_SNAPSHOTS=str(pages))

        def launch(stack, index, label, arm):
            diagnostic = stack.enter_context((out / f"{index}-{label}.log").open("xb"))
            worker = prior.Resident(builds / arm / "resident", env, diagnostic)
            stack.callback(worker.stop)
            reply = worker.receive(240)
            emit("ready", block=index, id=label, reply=reply)
            require(reply["pid"] == worker.proc.pid and reply["ready"] and reply["workers"] == 4
                    and reply["format"] == "f16" and reply["shape"] == [24,896,14,2,64]
                    and not reply["instrumented"], "wrong resident")
            return worker

        def finish(index, label, worker):
            reply = worker.request("quit")
            code = worker.proc.wait(30)
            emit("exit", block=index, id=label, reply=reply, code=code)
            require(reply == {"stopped": True} and code == 0, "unclean resident exit")

        with ExitStack() as stack:
            builder = launch(stack, -1, "builder", "A")
            # Match the earlier builder's intermediate endpoint and continuation.
            for prefix in (1024, PREFIX):
                req = dict(op="export", sessions=SESSIONS, prefix=prefix)
                builder.proc.stdin.write(json.dumps(req).encode() + b"\n")
                builder.proc.stdin.flush()
                reply = builder.receive(1800)
            emit("export", reply=reply)
            require(reply["file_sha256"] == probe.sha(pages / f"{SESSIONS}-{PREFIX}.bin") == snapshot_sha()
                    and reply["endpoint"] == endpoint and reply["prepare"]["prompt_sha256"] == prompt,
                    "canonical snapshot differs from archive")
            finish(-1, "builder", builder)
        print("Canonical snapshot verified", flush=True)

        for index, block in enumerate(blocks()):
            with ExitStack() as stack:
                workers = {label: launch(stack, index, label, label[0]) for label in block["launch"]}
                for label in IDS:
                    reply = workers[label].request("load", sessions=SESSIONS, prefix=PREFIX, ids=signature["ids"])
                    emit("load", block=index, id=label, reply=reply)
                    require(reply == dict(endpoint=endpoint, file_sha256=snapshot_sha()),
                            "resident loaded different snapshot")

                def sample(event, label, mode, **fields):
                    reply = workers[label].request(mode)
                    emit(event, block=index, id=label, mode=mode, reply=reply, **fields)
                    require(reply["signature"] == signature and reply["tile_endpoint"] == endpoint,
                            "tile or decode output differs from archive")

                sample("warm", "C", "post")
                for label in IDS:
                    sample("warm", label, "control-tile")
                for key, label, mode in contrasts(block):
                    sample("timed", label, mode, contrast=key)
                for label in IDS:
                    reply = workers[label].request("verify")
                    emit("verify", block=index, id=label, reply=reply)
                    require(reply == endpoint, "immutable parent changed")
                for label in reversed(block["launch"]):
                    finish(index, label, workers[label])
            print(f"Completed block {index + 1}/8", flush=True)
        emit("complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("arm", choices=("A", "C"))
    build.add_argument("builds", type=Path)
    run = commands.add_parser("run")
    for arg in ("snapshot", "builds", "out"):
        run.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.command == "build":
        base.build(args.arm, args.builds.resolve())
    else:
        collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
