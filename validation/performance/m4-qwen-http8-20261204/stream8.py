#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Collect ordinary eight-token streaming timings on the pinned M4 executables."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import lru_cache
import importlib.util
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from threading import Barrier
import time

HERE = Path(__file__).resolve().parent
P = json.loads((HERE / "protocol.json").read_bytes())
PREVIOUS = HERE.parent / P["first_study"]
spec = importlib.util.spec_from_file_location("previous_http", PREVIOUS / "long_http.py")
previous = importlib.util.module_from_spec(spec)
spec.loader.exec_module(previous)
http = previous.http
previous.configure()
COUNT = P["completion_tokens"]
http.SPEC["sampling"] = {**http.SPEC["sampling"], "max_tokens": COUNT}
probe, require = http.probe, http.require


def schedule(phase):
    for wave, (launch, measure, cells) in enumerate(P["phases"][phase]):
        yield wave, launch, measure, cells


@lru_cache(maxsize=1)
def references():
    tokens = {}
    for line in (PREVIOUS / "http/http.jsonl").read_bytes().splitlines():
        row = json.loads(line)
        if row["event"] in ("warm", "timed"):
            for client, response in enumerate(row["responses"]):
                token = response["tokens"][0]
                key = row["length"], client
                require(tokens.setdefault(key, token) == token, "inconsistent historical token")
    return tokens


def inputs():
    paths = (Path(__file__), HERE / "protocol.json", PREVIOUS / "http/http-freeze.json")
    return {**previous.inputs(), **{str(p.relative_to(previous.ROOT)):probe.sha(p) for p in paths}}


def freeze_expected():
    recorded = json.loads((PREVIOUS / "http/http-freeze.json").read_bytes())
    return {**recorded, "inputs": inputs()}


def check_response(tokens, done, length, client):
    require(len(tokens) == COUNT and all(
        set(t) == {"token_id", "text"} and type(t["token_id"]) is int and
        0 <= t["token_id"] < 151936 and isinstance(t["text"], str) for t in tokens
    ), "invalid or missing token events")
    require(tokens[0] == references()[length, client], "first token differs from #109")
    expected = dict(text="".join(t["text"] for t in tokens),
                    token_ids=[t["token_id"] for t in tokens], completion_tokens=COUNT,
                    prompt_tokens=length, finish_reason="length")
    require(done == expected, "terminal response differs from the SSE sequence")


def read_stream(reader, length, client, clock=time.monotonic_ns):
    heartbeats = 0
    tokens, token_ns = [], []
    done = None
    while True:
        line = reader.readline(65537)
        if not line:
            break
        require(done is None, "unexpected bytes after terminal SSE event")
        if line == b": keep-alive\n":
            require(reader.readline(2) == b"\n", "broken heartbeat")
            heartbeats += 1
            continue
        require(line in (b"event: token\n", b"event: done\n"), "unexpected SSE event")
        data = reader.readline(65537)
        require(data.startswith(b"data: ") and len(data) <= 65536 and data.endswith(b"\n") and
                reader.readline(2) == b"\n", "incomplete SSE frame")
        received = clock()
        value = json.loads(data[6:])
        if line == b"event: token\n":
            tokens.append(value)
            token_ns.append(received)
        else:
            done = value
    require(done is not None, "incomplete stream")
    check_response(tokens, done, length, client)
    return dict(first=token_ns[0], end=clock(), token_ns=token_ns,
                tokens=tokens, done=done, heartbeats=heartbeats)


def post(port, length, client, barrier):
    data = json.dumps(http.payload(length, client), separators=(",", ":")).encode()
    connection = http.HTTPConnection("127.0.0.1", port, timeout=1830)
    try:
        barrier.wait(timeout=10)
        begin = time.monotonic_ns()
        connection.request("POST", "/v1/completions", body=data, headers={"Content-Type":"application/json"})
        response = connection.getresponse()
        require(response.status == 200 and response.getheader("Content-Type") == "text/event-stream",
                f"expected streaming success, got HTTP {response.status}")
        stream = read_stream(response, length, client)
        return dict(begin=begin, session=client, payload_sha256=http.workload_hash(length, client), **stream)
    finally:
        connection.close()


def check_group(row):
    length, sessions = row["length"], row["sessions"]
    before, after = http.check_idle(row["before"]), http.check_idle(row["after"])
    expected = dict(submitted=sessions, completed=sessions, released=sessions,
                    generated_tokens=sessions*COUNT, input_tokens=sessions*length)
    require(all(after[key]-before[key] == delta for key, delta in expected.items()), "unexpected engine work")
    ticks = after["ticks"] - before["ticks"]
    chunks = (length + 31) // 32
    require(ticks == chunks+COUNT-1 if sessions == 1 else chunks+COUNT-1 <= ticks < 2*chunks,
            "unexpected ticks or no evidence of shared prefill")
    require(after["peak_tick_tokens"] <= 64, "over token budget")
    responses = row["responses"]
    require(len(responses) == sessions, "wrong session count")
    for client, response in enumerate(responses):
        stamps = response["token_ns"]
        require(response["session"] == client and response["payload_sha256"] == http.workload_hash(length, client)
                and type(response["heartbeats"]) is int and response["heartbeats"] >= 0
                and len(stamps) == COUNT and response["first"] == stamps[0]
                and all(type(v) is int for v in [response["begin"], *stamps, response["end"]])
                and 0 < response["begin"] < stamps[0]
                and all(a < b for a,b in zip(stamps, stamps[1:]))
                and stamps[-1] < response["end"], "invalid request or event clocks")
        check_response(response["tokens"], response["done"], length, client)
    require(max(r["begin"] for r in responses) < min(r["first"] for r in responses), "requests did not overlap")


def collect(phase, snapshot, builds, out):
    expected = freeze_expected()
    http.inputs = inputs
    require(http.prepare_freeze(builds) == expected, "collector or binaries differ from freeze")
    host = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), host) == ("Darwin", "arm64", P["host"]), "requires Apple M4")
    out.mkdir()
    freeze = out / "freeze.json"
    http.write_new(freeze, expected)
    with (out / "http.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as tmp:
        initial = probe.memory()

        def emit(event, **fields):
            row = dict(event=event, time_ns=time.monotonic_ns(), memory=probe.memory(), **fields)
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=journal)
            require(row["memory"]["free_percent"] >= 30 and row["memory"]["swapouts"] == initial["swapouts"],
                    "memory guard failed")
            return row

        emit("start", phase=phase, freeze=probe.sha(freeze), initial=initial)
        model = Path(tmp)
        http.stage(snapshot, model, http.MODEL["files"])
        vocab = json.loads((model / "tokenizer.json").read_bytes())["model"]["vocab"]
        for phrase, ids in zip(http.SPEC["phrases"], http.SPEC["phrase_ids"]):
            require([vocab["Ġ"+word] for word in phrase.split()] == ids, "prompt vocabulary mismatch")
        del vocab
        for wave, launch, measure, cells in schedule(phase):
            with ExitStack() as cleanup:
                residents = {}
                for arm in launch:
                    process, port, health = http.server(cleanup, out, arm, builds/arm/"monolith", model, wave)
                    residents[arm] = process, port
                    emit("ready", wave=wave, arm=arm, pid=process.pid, health=health)

                def group(event, arm, length, sessions):
                    process, port = residents[arm]
                    before = http.health(port)
                    barrier = Barrier(sessions)
                    with ThreadPoolExecutor(sessions) as pool:
                        futures = [pool.submit(post, port, length, client, barrier) for client in range(sessions)]
                        if any(f.exception() is not None for f in futures):
                            emit("failed", wave=wave, arm=arm, length=length, sessions=sessions, before=before,
                                 responses=[str(f.exception()) if f.exception() else f.result() for f in futures])
                            raise ValueError("HTTP request failed; partial group retained")
                        responses = [f.result() for f in futures]
                    row = emit(event, wave=wave, arm=arm, length=length, sessions=sessions, pid=process.pid,
                               before=before, after=http.health(port), responses=responses)
                    check_group(row)
                    print(f"{phase} wave {wave+1} {arm} {event} {length}x{sessions} complete", flush=True)

                for arm in "AB":
                    group("warm", arm, 8, 1)
                for length, sessions in cells:
                    for arm in measure:
                        group("timed", arm, length, sessions)
                for arm in reversed(launch):
                    process, port = residents[arm]
                    health = http.health(port)
                    code = http.stop(process)
                    emit("stopped", wave=wave, arm=arm, pid=process.pid, health=health, code=code)
                    require(code == 0, "unclean serving exit")
        emit("complete")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("phase", choices=P["phases"])
    for argument in ("snapshot", "builds", "out"):
        cli.add_argument(argument, type=Path)
    args = cli.parse_args()
    collect(args.phase, args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
