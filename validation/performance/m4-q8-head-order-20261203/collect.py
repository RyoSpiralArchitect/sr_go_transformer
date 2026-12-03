#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Repeat the #102 single-session first wave with forward and reversed measurement slots."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-single-20261202"
sys.path.insert(0, str(PRIOR))
import head
from trial import SPEC as ORDINARY, golden, probe, same_json, stage

MODEL = "llama32-3b"
CASE = dict(sessions=1, prefix=128, kv="f16")
ARMS = {"A": "A", "B": "C"}


def checked_builds(directory):
    manifest = head.read(PRIOR / "builds.json")
    head.require(head.identities() == head.read(PRIOR / "pins.json"), "changed #102 inputs or drivers")
    head.require(head.read(directory / "builds.json") == manifest, "unexpected ordinary build manifest")
    for arm in ARMS.values():
        root, recorded = directory / arm, manifest[arm]
        head.require(probe.sha(root / "resident.test") == recorded["binary"], "executable changed: " + arm)
        for name, digest in recorded["sources"].items():
            head.require(probe.sha(root / name) == digest, "build source changed: " + name)
    return {arm: manifest[arm]["binary"] for arm in ARMS.values()}


def first_wave():
    """Read the frozen original orders and confirm them against the actual timed slots."""
    source = PRIOR / "ordinary" / "llama-first.jsonl"
    expected = head.read(PRIOR / "decision.json")["ordinary"]["blocks"]["llama-first"]["journal_sha256"]
    head.require(probe.sha(source) == expected, "wrong #102 first-block journal")
    rows = list(map(json.loads, source.read_bytes().splitlines()))
    design = ORDINARY["waves"][0]
    head.require(design["load"] == "AB" and design["sessions"][0] == 1 and
                 ORDINARY["prefix"] == CASE["prefix"] and ORDINARY["kv"] == CASE["kv"] and
                 ORDINARY["replays_per_sample"] == 2, "unexpected #102 first-wave geometry")
    for i, order in enumerate(design["orders"]):
        observed = [(r["label"], r["repeat"]) for r in rows if r["event"] == "decode" and
                    r["sessions"] == 1 and r["wave"] == 0 and r["round"] == i]
        head.require(observed == [(label, rep) for label in order for rep in range(2)], "unexpected #102 order")
    return design["orders"], expected


def run(snapshot, builds, out):
    spec = head.read(HERE / "protocol.json")
    head.require(spec["blocks"] == ["original", "reversed", "reversed", "original"], "wrong block order")
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    head.require((platform.system(), platform.machine(), cpu) == ("Darwin", "arm64", "Apple M4"),
                 "requires Apple M4")
    binaries = checked_builds(builds)
    orders, previous = first_wave()
    start, ready, warm = golden(MODEL)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as log:

        def emit(event, **data):
            print(json.dumps(dict(event=event, time_ns=time.monotonic_ns(), **data),
                             separators=(",", ":"), allow_nan=False), file=log)

        initial = probe.memory()

        def guard(value):
            if value["free_percent"] < ORDINARY["decision"]["min_free_percent"] or value["swapouts"] != initial["swapouts"]:
                emit("memory_stop", memory=value)
                raise ValueError("memory outside protocol limits")
            return value

        def memory():
            return guard(probe.memory())

        emit("start", model=MODEL, cpu=cpu, revision=start["revision"], files=start["files"],
             protocol=probe.sha(HERE / "protocol.json"), collector=probe.sha(HERE / "collect.py"),
             builds=probe.sha(PRIOR / "builds.json"), parent_journal=previous, binaries=binaries, memory=initial)
        guard(initial)
        seen_pids = set()
        for block, order_name in enumerate(spec["blocks"]):
            emit("block_start", block=block, order=order_name, memory=memory())
            with TemporaryDirectory(dir=out) as temp, ExitStack() as cleanup:
                stage(snapshot, Path(temp), start["files"])
                env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=temp,
                           MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
                workers = {}
                for arm in ARMS.values():
                    memory()
                    stderr = cleanup.enter_context((out / f"{block}-{arm}.log").open("xb"))
                    binary = builds / arm / "resident.test"
                    head.require(probe.sha(binary) == binaries[arm], "executable changed before load")
                    worker = probe.Worker(binary, env, stderr)
                    cleanup.callback(worker.stop)
                    workers[arm] = worker
                    pid = worker.proc.pid
                    head.require(pid not in seen_pids, "unexpected reused process ID")
                    seen_pids.add(pid)
                    result = worker.receive(300)
                    emit("ready", block=block, arm=arm, pid=pid, result=result, memory=memory())
                    head.require(same_json(result, ready), "model or runtime geometry changed")
                for arm, worker in workers.items():
                    result = worker.ask("prepare", CASE, 300)
                    emit("warm", block=block, arm=arm, pid=worker.proc.pid, result=result, memory=memory())
                    head.require(same_json(result, warm[1]), "prepared checkpoint or warm forward changed")
                for rnd, order in enumerate(orders):
                    labels = order if order_name == "original" else order[::-1]
                    for slot, label in enumerate(labels):
                        arm = ARMS[label.upper()]
                        worker = workers[arm]
                        for repeat in range(ORDINARY["replays_per_sample"]):
                            begin = time.monotonic_ns()
                            result = worker.ask("decode", CASE)
                            end = time.monotonic_ns()
                            emit("decode", block=block, round=rnd, slot=slot, label=label, arm=arm,
                                 pid=worker.proc.pid, repeat=repeat, begin_ns=begin, end_ns=end, result=result)
                            head.require(same_json(result["Signature"], warm[1]["decode"]), "decode signature changed")
                            ns = result["Ns"]
                            head.require(len(ns) == 7 and all(type(n) is int and n > 0 for n in ns)
                                         and sum(ns) <= end - begin, "invalid per-forward duration")
                    emit("round_end", block=block, round=rnd, memory=memory())
                for arm, worker in workers.items():
                    rss = worker.rss_kib()
                    answer = worker.ask("quit")
                    code = worker.proc.wait(10)
                    emit("stopped", block=block, arm=arm, pid=worker.proc.pid, code=code, rss_kib=rss)
                    head.require(answer == {"stopped": True} and code == 0, "unclean resident exit")
            emit("block_end", block=block, order=order_name, memory=memory())
            print(f"Completed block {block + 1} ({order_name})", flush=True)
        emit("complete", memory=memory())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("snapshot", "builds", "out"):
        cli.add_argument(arg, type=Path)
    args = cli.parse_args()
    run(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
