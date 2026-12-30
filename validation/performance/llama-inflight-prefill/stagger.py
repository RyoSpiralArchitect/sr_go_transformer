# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Paired, staggered localhost SSE clients against ordinary serve binaries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "m4-llama-gate-ttft"))
import http_probe as http
from http_probe import CLOCK, emit, metrics, request, require, serve

LAG_NS = 40_000_000


def schedule(order, wave, length):
    if length == 64:
        # Cross process order, client order and paired measurement order.
        for arm in order:
            yield arm, "warm", -1, "A"
        for i in range(6):
            kinds = [("matching", ("AB", "BA")[i % 2])]
            if i in (0, 2, 3, 5):
                kinds.append(("different", ("AC", "CA")[(i // 2 + wave) % 2]))
            if i in (0, 1, 4, 5):
                kinds.append(("single", "A"))
            if (i + wave) % 2:
                kinds.reverse()
            for group, cohort in kinds:
                for arm in order if i % 2 == 0 else order[::-1]:
                    yield arm, group, i, cohort
    else:
        require(length == 1024, "unexpected length")
        for i in range(2):
            for arm in order if i == 0 else order[::-1]:
                yield arm, "matching", i, ("AB", "BA")[i % 2]
        for arm in order:
            yield arm, "single", 0, "A"


class Issue:
    def __init__(self, slot, port, before, barrier, ready, start, middle):
        self.slot, self.port, self.before = slot, port, before
        self.barrier, self.ready, self.start, self.middle = barrier, ready, start, middle

    def wait(self, timeout):
        self.barrier.wait(timeout=timeout)
        if self.slot == 0:
            self.start[0] = CLOCK()
            self.ready.set()
            return
        require(self.ready.wait(timeout=timeout), "leader did not start")
        remaining = self.start[0] + LAG_NS // 2 - CLOCK()
        if remaining > 0:
            time.sleep(remaining / 1e9)
        mid = metrics(self.port)
        self.middle.update(
            submitted=mid["submitted_total"] - self.before["submitted_total"],
            ticks=mid["ticks_total"] - self.before["ticks_total"],
            computing=mid["computing_sessions"], active=mid["active"])
        remaining = self.start[0] + LAG_NS - CLOCK()
        if remaining > 0:
            time.sleep(remaining / 1e9)
        self.start[self.slot] = CLOCK()


def collect(pool, port, prompts, arm, group, pair, cohort, length, chunk, wave):
    before = metrics(port)
    participants = len(cohort)
    ready = threading.Event()
    start, middle = [0] * participants, {}
    rendezvous = threading.Barrier(participants)
    futures = [pool.submit(request, port, prompts[letter], length, 8,
                           Issue(j, port, before, rendezvous, ready, start, middle))
               for j, letter in enumerate(cohort)]
    responses = [future.result() for future in futures]
    after = metrics(port)
    for stream, stamp in zip(responses, start):
        stream["start"] = stamp - start[0]
        stream["times"] = [t - start[0] for t in stream["times"]]
        stream["end"] -= start[0]
    counters = {k: after[k + "_total"] - before[k + "_total"] for k in http.COUNTERS}
    counters["coalesced"] = (after.get("coalesced_tokens_total", 0) -
                             before.get("coalesced_tokens_total", 0))
    idle = {key: after[key] for key in ("active", "queue_depth", "admission_used",
            "kv_reserved_bytes", "computing_sessions", "rejected_total", "canceled_total",
            "failed_total", "slow_consumers_total", "prefix_bytes")}
    emit(arm=arm, group=group, pair=pair, cohort=cohort, length=length, chunk=chunk,
         wave=wave, streams=responses, delta=counters, mid=middle, idle=idle,
         workspace=after["workspace_float_bytes"], kv=after["kv_allocated_bytes"],
         workers=after["kernel_workers"], peak=after["peak_tick_tokens"])
    require(not any(idle.values()) and after["kernel_workers"] == 4, "lifecycle error")
    require(counters["submitted"] == counters["completed"] == counters["released"] == participants
            and counters["prefix_hits"] == counters["prefix_tokens_reused"] == 0
            and counters["input_tokens"] + counters["coalesced"] == length * participants
            and counters["generated_tokens"] == sum(len(r["times"]) for r in responses),
            "counter mismatch")


def run(model, inputs, folder, bins, order, enabled, wave, length):
    require(set(order) == {"D", "P"} and len(order) == 2, "arm order")
    require(wave in (0, 1) and length in (64, 1024), "suite")
    chunk = 16 if length == 64 else 64
    flags = list(http.FLAGS)
    flags[flags.index("-kv-mib") + 1] = str(7 * ((length + 8 + 31) // 32))
    manifest = json.loads((inputs / "manifest.json").read_text())
    prompts = {}
    for letter in "ABC":
        key = letter + str(length)
        text = (inputs / (key + ".txt")).read_text()
        require(sha256(text.encode()).hexdigest() == manifest[key]["sha"], "input changed")
        prompts[letter] = text
    folder.mkdir(exist_ok=False)
    ports = {}
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as pool:
        for arm in order:
            http.FLAGS = flags + (["-coalesce-prefill"] if arm == "P" and enabled else [])
            ports[arm] = stack.enter_context(serve(bins / arm, model, folder, arm, chunk, False))
        for arm, *args in schedule(order, wave, length):
            collect(pool, ports[arm], prompts, arm, *args, length, chunk, wave)
    emit(complete=True, wave=wave, order=order, length=length, enabled=enabled)


if __name__ == "__main__":
    model, inputs, folder, bins, order, enabled, wave, length = sys.argv[1:]
    require(enabled in ("0", "1"), "enabled")
    run(Path(model), Path(inputs), Path(folder), Path(bins), order, enabled == "1", int(wave),
        int(length))
