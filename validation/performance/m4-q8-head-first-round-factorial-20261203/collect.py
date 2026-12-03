#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Run one Llama round for every combination of warmup and measurement order."""
import argparse
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-order-20261203"
module_spec = importlib.util.spec_from_file_location("first_wave", PRIOR / "collect.py")
first_wave = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(first_wave)
probe, require = first_wave.probe, first_wave.head.require


def design():
    protocol = first_wave.head.read(HERE / "protocol.json")
    panels = protocol["panels"]
    expected_cells = {(warm, timed) for warm in ("AC", "CA") for timed in ("AC", "CA")}
    require(len(panels) == 2 and len(panels[0]) == 4 and panels[1] == panels[0][::-1] and
            {(cell["warm"], cell["timed"]) for cell in panels[0]} == expected_cells,
            "expected two counterbalanced panels of the four factorial cells")
    pins = dict(parent_collector=probe.sha(PRIOR / "collect.py"), parent_journal=probe.sha(PRIOR / "events.jsonl"),
                builds=probe.sha(first_wave.PRIOR / "builds.json"))
    for key, spec_key in (("parent_collector", "parent_collector_sha256"), ("parent_journal", "parent_journal_sha256"),
                          ("builds", "parent_builds_sha256")):
        require(pins[key] == protocol[spec_key], "changed source for " + key)
    orders, _ = first_wave.first_wave()
    require(orders[0] == "AabB", "wrong first-round measurement order")
    return panels, pins


def collect(snapshot, builds, out):
    panels, pins = design()
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), cpu) == ("Darwin", "arm64", "Apple M4"), "requires Apple M4")
    binaries = first_wave.checked_builds(builds)
    start, ready, warm = first_wave.golden(first_wave.MODEL)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as journal:
        def emit(event, **fields):
            print(json.dumps(dict(event=event, time_ns=time.monotonic_ns(), **fields),
                             separators=(",", ":"), allow_nan=False), file=journal)

        initial = probe.memory()

        def guard(sample):
            if sample["free_percent"] < first_wave.ORDINARY["decision"]["min_free_percent"] or sample["swapouts"] != initial["swapouts"]:
                emit("memory_stop", memory=sample)
                raise ValueError("memory outside the first-wave limits")
            return sample

        def memory():
            return guard(probe.memory())

        emit("start", model=first_wave.MODEL, cpu=cpu, revision=start["revision"], files=start["files"],
             protocol=probe.sha(HERE / "protocol.json"), collector=probe.sha(HERE / "collect.py"),
             binaries=binaries, memory=initial, **pins)
        guard(initial)
        seen = set()
        for panel, cells in enumerate(panels):
            for cell, orders in enumerate(cells):
                def record(event, **fields):
                    emit(event, panel=panel, cell=cell, **fields)

                warm_order, timed_order = orders["warm"], orders["timed"]
                record("cell_start", warm_order=warm_order, timed_order=timed_order, memory=memory())
                with TemporaryDirectory(dir=out) as folder, ExitStack() as cleanup:
                    first_wave.stage(snapshot, Path(folder), start["files"])
                    env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=folder,
                               MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS), MONOLITH_M4_GPT2="0")
                    workers = {}
                    for arm in "AC":
                        memory()
                        stderr = cleanup.enter_context((out / f"{panel}-{cell}-{arm}.log").open("xb"))
                        binary = builds / arm / "resident.test"
                        require(probe.sha(binary) == binaries[arm], "executable changed before launch")
                        worker = probe.Worker(binary, env, stderr)
                        cleanup.callback(worker.stop)
                        workers[arm] = worker
                        pid = worker.proc.pid
                        require(pid not in seen, "reused process identity")
                        seen.add(pid)
                        result = worker.receive(300)
                        record("ready", arm=arm, pid=pid, result=result, memory=memory())
                        require(first_wave.same_json(result, ready), "model or runtime geometry changed")
                    for arm in warm_order:
                        worker = workers[arm]
                        begin = time.monotonic_ns()
                        result = worker.ask("prepare", first_wave.CASE, 300)
                        end = time.monotonic_ns()
                        record("warm", arm=arm, pid=worker.proc.pid, begin_ns=begin, end_ns=end,
                               result=result, memory=memory())
                        require(first_wave.same_json(result, warm[1]), "prepared checkpoint changed")
                    labels = "AabB" if timed_order == "AC" else "BbaA"
                    for slot, label in enumerate(labels):
                        arm = first_wave.ARMS[label.upper()]
                        worker = workers[arm]
                        for repeat in range(first_wave.ORDINARY["replays_per_sample"]):
                            begin = time.monotonic_ns()
                            result = worker.ask("decode", first_wave.CASE)
                            end = time.monotonic_ns()
                            record("decode", round=0, slot=slot, label=label, arm=arm, pid=worker.proc.pid,
                                   repeat=repeat, begin_ns=begin, end_ns=end, result=result)
                            require(first_wave.same_json(result["Signature"], warm[1]["decode"]),
                                    "decode signature changed")
                            ns = result["Ns"]
                            require(len(ns) == 7 and all(type(n) is int and n > 0 for n in ns) and
                                    sum(ns) <= end - begin, "invalid forward durations")
                    for arm, worker in workers.items():
                        rss, sample = worker.rss_kib(), memory()
                        answer = worker.ask("quit")
                        code = worker.proc.wait(10)
                        record("stopped", arm=arm, pid=worker.proc.pid, code=code, rss_kib=rss, memory=sample)
                        require(answer == {"stopped": True} and code == 0, "unclean resident exit")
                record("cell_end", warm_order=warm_order, timed_order=timed_order, memory=memory())
                print(f"Completed panel {panel + 1}, cell {cell + 1} (warm {warm_order}, timed {timed_order})",
                      flush=True)
        emit("complete", memory=memory())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("snapshot", "builds", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
