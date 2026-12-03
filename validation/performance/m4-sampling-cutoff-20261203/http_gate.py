#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Measure seeded Qwen completions from the released and candidate localhost servers."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
from http.client import HTTPConnection
import json
from pathlib import Path
import platform
import re
import signal
import socket
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-q8-head-20261201"))
from measure import probe, stage

SPEC = json.loads((HERE / "http-protocol.json").read_bytes())


def require(value, message):
    if not value:
        raise ValueError(message)


def header():
    binaries = json.loads((HERE / "binaries.json").read_bytes())
    require(set(binaries) == {"A", "B"} and binaries["A"]["revision"] == "b22569c1a3f68c9329991c2d83d734e2a96cf22e"
            and len({b["sha256"] for b in binaries.values()}) == 2
            and binaries["A"]["revision"] != binaries["B"]["revision"]
            and all(re.fullmatch("[a-f0-9]{64}", b["sha256"]) and re.fullmatch("[a-f0-9]{40}", b["revision"])
                    for b in binaries.values()), "invalid binary identities")
    return dict(binaries=binaries, cpu=SPEC["cpu"], protocol=probe.sha(HERE / "http-protocol.json"),
                collector=probe.sha(HERE / "http_gate.py"))


def pairs(wave):
    original = list(zip(SPEC["wave0"], SPEC["pair_seeds"]))
    return original if wave == 0 else [(order[::-1], seed) for order, seed in reversed(original)]


def request(port, path, payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=90)
    try:
        data = None if payload is None else json.dumps(payload).encode()
        begin = time.monotonic_ns()
        connection.request("GET" if data is None else "POST", path, body=data,
                            headers={"Content-Type": "application/json"})
        resp = connection.getresponse()
        body = resp.read()
        end = time.monotonic_ns()
        require(resp.status == 200, f"{path} returned HTTP {resp.status}: {body[:200]!r}")
        return body.decode(), begin, end
    finally:
        connection.close()


def stop(process):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
    try:
        return process.wait(20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise RuntimeError("server did not exit cleanly")


def run(snapshot, binaries, out):
    h = header()
    require((platform.system(), platform.machine(), probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"))
            == ("Darwin", "arm64", SPEC["cpu"]), "requires an Apple M4")
    out.mkdir(parents=True, exist_ok=False)
    with (out / "events.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as folder:
        def emit(event, **fields):
            print(json.dumps(dict(event=event, time_ns=time.monotonic_ns(), **fields), separators=(",", ":")), file=journal)

        initial = probe.memory()

        def guard(sample):
            if sample["swapouts"] != initial["swapouts"] or sample["free_percent"] < SPEC["gate"]["min_free_percent"]:
                emit("memory_stop", memory=sample)
                raise ValueError("memory outside frozen limits")
            return sample

        emit("start", header=h, memory=initial)
        guard(initial)
        stage(snapshot, Path(folder), SPEC["files"])
        env = probe.isolated_go_environment()
        for wave, load in enumerate(SPEC["load_orders"]):
            with ExitStack() as cleanup:
                residents = {}
                for arm in load:
                    binary = binaries[arm]
                    require(probe.sha(binary) == h["binaries"][arm]["sha256"], "wrong binary " + arm)
                    with socket.socket() as endpoint:
                        endpoint.bind(("127.0.0.1", 0))
                        port = endpoint.getsockname()[1]
                    log = cleanup.enter_context((out / f"{wave}-{arm}.log").open("xb"))
                    cmd = [binary, "serve", "-hf-model", folder, "-addr", f"127.0.0.1:{port}",
                           "-threads", str(SPEC["workers"]), "-kernel-workers", str(SPEC["workers"]),
                           "-max-batch", str(SPEC["max_batch"]), "-context", str(SPEC["context"]),
                           "-prefill-chunk", str(SPEC["prefill_chunk"]), "-prefix-cache-mib", str(SPEC["prefix_cache_mib"]),
                           "-weight-format", SPEC["weights"], "-kv-format", SPEC["kv"],
                           "-weight-mib", "2048", "-kv-mib", "64"]
                    p = subprocess.Popen(cmd, env=env, stdout=log, stderr=log)
                    cleanup.callback(stop, p)
                    until = time.monotonic() + 180
                    while p.poll() is None and time.monotonic() < until:
                        try:
                            health = json.loads(request(port, "/healthz")[0])
                            if health["status"] == "ok" and health["stats"]["kernel_workers"] == SPEC["workers"]:
                                break
                            time.sleep(.1)
                        except ConnectionRefusedError:
                            time.sleep(.1)
                    else:
                        raise RuntimeError(f"server {arm} failed to become ready")
                    residents[arm] = (p, port)
                    emit("ready", wave=wave, arm=arm, pid=p.pid, health=health, memory=guard(probe.memory()))

                def complete(event, arm, seed, **fields):
                    p, port = residents[arm]
                    body, begin, end = request(port, "/v1/completions", dict(SPEC["request"], seed=seed))
                    emit(event, wave=wave, arm=arm, seed=seed, pid=p.pid, begin=begin, end=end, body=body, **fields)

                for arm in load:
                    for seed in SPEC["seeds"]:
                        complete("warm", arm, seed)
                for i, (order, seed) in enumerate(pairs(wave)):
                    for slot, arm in enumerate(order):
                        complete("timed", arm, seed, pair=i, slot=slot)
                    emit("pair_end", wave=wave, pair=i, memory=guard(probe.memory()))
                for arm, (p, port) in residents.items():
                    health = json.loads(request(port, "/healthz")[0])
                    emit("stopped", wave=wave, arm=arm, pid=p.pid, health=health, code=stop(p))
                print(f"Completed HTTP wave {wave + 1}", flush=True)
        emit("complete", memory=guard(probe.memory()))


def score(path):
    it = iter(map(json.loads, path.read_bytes().splitlines()))
    last, free, swaps = 0, [], []
    pids, reference = set(), {}
    mixed, noise = [], []
    durations = {a: [] for a in "AB"}
    parameters = None

    def take(event, **fields):
        nonlocal last
        r = next(it, None)
        require(isinstance(r, dict) and r.get("event") == event and all(r.get(k) == v for k,v in fields.items()),
                f"unexpected {event} or schedule")
        require(type(r["time_ns"]) is int and r["time_ns"] > last, "invalid event time")
        last = r["time_ns"]
        if event in ("start", "ready", "pair_end", "complete"):
            m = r["memory"]
            require(type(m["free_percent"]) is int and 0 <= m["free_percent"] <= 100 and
                    type(m["swapouts"]) is int and m["swapouts"] >= 0, "invalid memory sample")
            free.append(m["free_percent"])
            swaps.append(m["swapouts"])
        return r

    take("start", header=header())
    for wave, load in enumerate(SPEC["load_orders"]):
        live, completed, tokens = {}, {a:0 for a in "AB"}, {a:0 for a in "AB"}
        for arm in load:
            row = take("ready", wave=wave, arm=arm)
            pid, h = row["pid"], row["health"]
            require(type(pid) is int and pid > 0 and pid not in pids and h["status"] == "ok"
                    and h["stats"]["submitted"] == 0 and h["stats"]["kernel_workers"] == SPEC["workers"]
                    and h["parameters"] > 0, "server did not start fresh")
            if parameters is None:
                parameters = h["parameters"]
            require(h["parameters"] == parameters, "different model")
            pids.add(pid)
            live[arm] = pid

        def reply(event, arm, seed, **fields):
            prev = last
            r = take(event, wave=wave, arm=arm, seed=seed, pid=live[arm], **fields)
            begin, end = r["begin"], r["end"]
            require(type(begin) is int and type(end) is int and prev <= begin < end <= last, "invalid request timing")
            body = r["body"]
            response = json.loads(body)
            require(type(response["text"]) is str and response["prompt_tokens"] > 0 and
                    len(response["token_ids"]) == response["completion_tokens"] and
                    all(type(i) is int and i >= 0 for i in response["token_ids"]), "invalid completion")
            require(reference.setdefault(seed, body) == body, "seeded completion bytes changed")
            completed[arm] += 1
            tokens[arm] += response["completion_tokens"]
            return end - begin

        for arm in load:
            for seed in SPEC["seeds"]:
                reply("warm", arm, seed)
        for i, (order, seed) in enumerate(pairs(wave)):
            a, b = [reply("timed", arm, seed, pair=i, slot=slot) for slot,arm in enumerate(order)]
            take("pair_end", wave=wave, pair=i)
            if order in ("AA", "BB"):
                noise.append(abs(Fraction(b, a) - 1))
            else:
                t = dict(zip(order,(a,b)))
                mixed.append((wave,order,Fraction(t["B"], t["A"])))
                for arm in "AB":
                    durations[arm].append(t[arm])
        for arm in load:
            r = take("stopped", wave=wave, arm=arm, pid=live[arm], code=0)
            h = r["health"]
            st = h["stats"]
            require(h["status"] == "ok" and h["parameters"] == parameters and
                    st["submitted"] == st["completed"] == completed[arm] and st["generated_tokens"] == tokens[arm]
                    and st["prefix_hits"] == st["failed"] == st["canceled"] == 0, "mismatched server counters")
    take("complete")
    sentinel = object()
    require(next(it, sentinel) is sentinel and len(mixed) == 16 and len(noise) == 8, "incomplete comparison")
    ratios = [r for _,_,r in mixed]
    center, variation = median(ratios), median(noise)
    waves = [median(r for w,_,r in mixed if w == i) for i in range(2)]
    orders = {k:median(r for _,o,r in mixed if o == k) for k in ("AB","BA")}
    wins = sum(r < 1 for r in ratios)
    outputs = {str(k):json.loads(v) for k,v in reference.items()}
    checks = dict(faster=center <= Fraction(str(SPEC["gate"]["max_median_ratio"])),
                  wins=wins >= SPEC["gate"]["min_mixed_wins"], waves=max(waves) < 1, order=max(orders.values()) < 1,
                  exceeds_noise=1-center > variation,
                  length=all(v["completion_tokens"] == 16 and v["finish_reason"] == "length" for v in outputs.values()),
                  memory=min(free) >= SPEC["gate"]["min_free_percent"] and min(swaps) == max(swaps))
    return dict(passed=all(checks.values()), checks=checks, journal_sha256=probe.sha(path), mixed_pairs=len(mixed),
                wins=wins, median_ratio=float(center), waves=list(map(float,waves)),
                orders={k:float(v) for k,v in orders.items()}, same_arm_pairs=len(noise),
                same_arm_median_absolute_change=float(variation), min_free_percent=min(free), new_swapouts=max(swaps)-min(swaps),
                median_request_ns={k:median(v) for k,v in durations.items()}, outputs=outputs)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    r = sub.add_parser("run")
    for arg in ("model", "a", "b", "out"):
        r.add_argument(arg, type=Path)
    sub.add_parser("score").add_argument("journal", type=Path)
    args = cli.parse_args()
    if args.action == "run":
        run(args.model.resolve(), {"A":args.a.resolve(),"B":args.b.resolve()}, args.out.resolve())
    else:
        print(json.dumps(score(args.journal), indent=2, allow_nan=False))
