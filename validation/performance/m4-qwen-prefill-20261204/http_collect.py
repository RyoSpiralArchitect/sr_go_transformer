#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build ordinary servers, freeze both identities, and replay a paired loopback TTFT trial."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from fractions import Fraction
from hashlib import sha256
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import platform
import re
import socket
from statistics import median
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from threading import Barrier
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "m4-sampling-cutoff-20261203"))
from http_gate import probe, request, stage, stop
sys.path.insert(0, str(HERE.parent / "m4-q8-head-single-20261202"))
from verify_release import verify

SPEC_PATH = HERE / "http-protocol.json"
SPEC = json.loads(SPEC_PATH.read_bytes())
MODEL_PATH = (HERE / SPEC["model_manifest"]).resolve()
MODEL = json.loads(MODEL_PATH.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def write_new(path, value):
    with path.open("x") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write("\n")


def build(arm, revision, builds):
    require(revision == SPEC["revisions"][arm], "unexpected arm revision")
    env = probe.isolated_go_environment()
    require(probe.command("go", "version", env=env) == SPEC["go"], "wrong Go toolchain")
    data = subprocess.check_output(["git", "archive", revision, "--", "cmd/monolith", "go.mod", "go.sum"], cwd=ROOT)
    directory = builds / arm
    directory.mkdir(parents=True, exist_ok=False)
    sources = {}
    with TemporaryDirectory(dir=builds) as tmp, tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            if not member.isfile() or member.name.endswith("_test.go"):
                continue
            body = archive.extractfile(member).read()
            path = Path(tmp) / member.name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(body)
            sources[member.name] = sha256(body).hexdigest()
        exe = (directory / "monolith").resolve()
        subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-o", exe, "./cmd/monolith"],
                       cwd=tmp, env=env, check=True)
    write_new(directory / "http-build.json", dict(revision=revision, go=SPEC["go"], sources=sources, sha256=probe.sha(exe)))


def prompt(length, session):
    require(length % 8 == 0, "length must be whole eight-word phrases")
    return SPEC["phrases"][session] * (length // 8)


def payload(length, session):
    return dict(SPEC["sampling"], prompt=prompt(length, session), seed=SPEC["seeds"][session])


def workload_hash(length, session):
    body = json.dumps(payload(length, session), separators=(",", ":")).encode()
    return sha256(body).hexdigest()


def inputs():
    deps = [Path(__file__).resolve(), SPEC_PATH, MODEL_PATH, Path(sys.modules["http_gate"].__file__),
            Path(sys.modules["measure"].__file__), Path(probe.__file__), Path(sys.modules[probe.memory.__module__].__file__),
            Path(sys.modules["verify_release"].__file__),
            ROOT / "scripts/compare_inference.py", ROOT / "scripts/quant_quality.py"]
    return {str(p.relative_to(ROOT)):probe.sha(p) for p in deps}


def check_build(arm, record):
    digest = sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(digest == SPEC["build_record_sha256"][arm], "build manifest digest differs for "+arm)


def prepare_freeze(builds):
    arms = {}
    for arm in "AB":
        record = json.loads((builds / arm / "http-build.json").read_bytes())
        require(record["sha256"] == probe.sha(builds / arm / "monolith") and
                record["go"] == SPEC["go"] and record["revision"] == SPEC["revisions"][arm], "wrong " + arm)
        check_build(arm,record)
        verify(record["revision"], record)
        arms[arm] = record
    require(arms["A"]["sha256"] != arms["B"]["sha256"] and arms["A"]["revision"] != arms["B"]["revision"],
            "identical arms")
    return dict(arms=arms, inputs=inputs(), model=MODEL["repo"],
                model_revision=MODEL["revision"], model_files=MODEL["files"])


def check_response(tokens, done, length):
    require(len(tokens) == 1 and set(tokens[0]) == {"token_id", "text"} and
            type(tokens[0]["token_id"]) is int and 0 <= tokens[0]["token_id"] < 151936 and
            isinstance(tokens[0]["text"], str) and bool(tokens[0]["text"]), "invalid or missing token event")
    require(set(done) == {"text", "token_ids", "completion_tokens", "prompt_tokens", "finish_reason"} and
            type(done["prompt_tokens"]) is int and done["prompt_tokens"] == length and
            type(done["completion_tokens"]) is int and done["completion_tokens"] == len(tokens) and
            isinstance(done["token_ids"], list) and all(type(n) is int for n in done["token_ids"]) and
            done["token_ids"] == [t["token_id"] for t in tokens] and
            done["text"] == "".join(t["text"] for t in tokens) and done["finish_reason"] in ("length","eos"),
            "invalid terminal response, token count, or streamed text")


def read_stream(reader, length, clock=time.monotonic_ns):
    heartbeats = 0
    tokens = []
    first = done = None
    while True:
        line = reader.readline(65537)
        if not line:
            break
        require(done is None, "unexpected bytes after terminal SSE event")
        if line == b": keep-alive\n":
            require(reader.readline(2) == b"\n", "broken heartbeat")
            heartbeats += 1
            continue
        require(line in (b"event: token\n", b"event: done\n"), "unexpected SSE event: " + repr(line[:160]))
        data = reader.readline(65537)
        require(data.startswith(b"data: ") and len(data) <= 65536 and data.endswith(b"\n") and
                reader.readline(2) == b"\n", "incomplete SSE frame")
        received = clock()
        value = json.loads(data[6:])
        if line == b"event: token\n":
            if first is None:
                first = received
            tokens.append(value)
        else:
            done = value
    require(done is not None and first is not None and heartbeats >= 1, "incomplete stream")
    check_response(tokens, done, length)
    return dict(first=first, end=clock(), tokens=tokens, done=done, heartbeats=heartbeats)


def post(port, length, session, barrier):
    data = json.dumps(payload(length, session), separators=(",", ":")).encode()
    connection = HTTPConnection("127.0.0.1", port, timeout=1830)
    try:
        barrier.wait(timeout=10)
        begin = time.monotonic_ns()
        connection.request("POST", "/v1/completions", body=data, headers={"Content-Type":"application/json"})
        response = connection.getresponse()
        require(response.status == 200 and response.getheader("Content-Type") == "text/event-stream",
                f"expected streaming success, got HTTP {response.status}")
        stream = read_stream(response, length)
        return dict(begin=begin, session=session, payload_sha256=sha256(data).hexdigest(), **stream)
    finally:
        connection.close()


def health(port):
    return json.loads(request(port, "/healthz")[0])


def server(cleanup, directory, arm, binary, model, wave):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cmd = [binary, "serve", "-hf-model", model, "-addr", f"127.0.0.1:{port}", *SPEC["serve_args"]]
    log = cleanup.enter_context((directory / f"http-{wave}-{arm}.log").open("xb"))
    process = subprocess.Popen(cmd, env=probe.isolated_go_environment(), stdout=log, stderr=log)
    cleanup.callback(stop, process)
    until = time.monotonic() + 180
    while process.poll() is None and time.monotonic() < until:
        try:
            h = health(port)
            if h["status"] == "ok" and h["stats"]["kernel_workers"] == 4:
                return process, port, h
            time.sleep(.1)
        except ConnectionRefusedError:
            time.sleep(.1)
    raise RuntimeError(f"server {arm} did not become ready")


def cells(wave):
    return SPEC["cells"] if wave == 0 else reversed(SPEC["cells"])


def run(snapshot, builds, out):
    freeze_path = out / "http-freeze.json"
    require(prepare_freeze(builds) == json.loads(freeze_path.read_bytes()), "freeze differs from binaries/collector")
    require((platform.system(), platform.machine(), probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"))
            == ("Darwin", "arm64", SPEC["host"]), "requires Apple M4")
    with (out / "http.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as folder:
        initial = probe.memory()

        def emit(event, **fields):
            row = dict(event=event, time_ns=time.monotonic_ns(), memory=probe.memory(), **fields)
            print(json.dumps(row, separators=(",",":"), allow_nan=False), file=journal)
            require(row["memory"]["free_percent"] >= 30 and row["memory"]["swapouts"] == initial["swapouts"],
                    "memory guard failed")

        emit("start", freeze=probe.sha(freeze_path), initial=initial)
        require(initial["free_percent"] >= 30, "initial memory guard failed")
        stage(snapshot, Path(folder), MODEL["files"])
        # On Qwen a space-prefixed word forms a byte-level pretoken. Pin every
        # vocabulary ID and verify the complete prompt count in every done response.
        vocab = json.loads((Path(folder) / "tokenizer.json").read_bytes())["model"]["vocab"]
        for phrase, ids in zip(SPEC["phrases"], SPEC["phrase_ids"]):
            require([vocab["Ġ" + word] for word in phrase.split()] == ids, "Qwen prompt vocabulary mismatch")
        del vocab
        for wave, order in enumerate(SPEC["waves"]):
            with ExitStack() as cleanup:
                residents = {}
                for arm in order:
                    process, port, h = server(cleanup, out, arm, builds/arm/"monolith", folder, wave)
                    residents[arm] = process, port
                    emit("ready", wave=wave, arm=arm, pid=process.pid, health=h)

                def group(event, arm, n, k):
                    process, port = residents[arm]
                    before = health(port)
                    barrier = Barrier(k)
                    with ThreadPoolExecutor(k) as workers:
                        futures = [workers.submit(post, port, n, s, barrier) for s in range(k)]
                        if any(future.exception() is not None for future in futures):
                            emit("failed", wave=wave, arm=arm, length=n, sessions=k, pid=process.pid, before=before,
                                 responses=[str(f.exception()) if f.exception() else f.result() for f in futures])
                            raise ValueError("HTTP request failed; partial group retained")
                        responses = [future.result() for future in futures]
                    after = health(port)
                    emit(event, wave=wave, arm=arm, length=n, sessions=k, pid=process.pid,
                         before=before, after=after, responses=responses)
                    check_group(before, after, responses, n, k)

                for arm in order:
                    group("warm", arm, 8, 1)
                for n, k in cells(wave):
                    for arm in order:
                        group("timed", arm, n, k)
                        print(f"HTTP wave {wave+1} {arm}, {n} tokens x {k} complete", flush=True)
                for arm, (process, port) in residents.items():
                    h = health(port)
                    emit("stopped", wave=wave, arm=arm, pid=process.pid, health=h, code=stop(process))
        emit("complete")


def check_idle(h):
    s = h["stats"]
    require(h["status"] == "ok" and h["parameters"] == SPEC["parameters"] and
            s["kernel_workers"] == 4 and 0 <= s["kv_allocated_bytes"] <= 256 << 20 and
            all(type(value) is int and value >= 0 for value in s.values()) and
            all(s[key] == 0 for key in ("active","queue","admission_used","computing","kv_reserved_bytes",
                                        "canceled","failed","rejected","slow_consumers",
                                        "prefix_hits","prefix_tokens_reused","prefix_bytes")), "server not idle/healthy")
    return s


def check_group(before, after, responses, n, k):
    b, a = check_idle(before), check_idle(after)
    require(before["parameters"] == after["parameters"] and len(responses) == k, "wrong model or session count")
    changes = dict(submitted=k, completed=k, released=k, generated_tokens=k, input_tokens=k*n)
    require(all(a[key] - b[key] == delta for key, delta in changes.items()), "unexpected engine work")
    ticks = a["ticks"] - b["ticks"]
    ceiling = (n + 31) // 32
    require(ticks == ceiling if k == 1 else ceiling <= ticks < k*ceiling, "no evidence of shared prefill ticks")
    require(a["peak_tick_tokens"] <= 64, "over token budget")
    for s, row in enumerate(responses):
        require(row["session"] == s and row["payload_sha256"] == workload_hash(n,s) and
                all(type(row[f]) is int for f in ("begin","first","end","heartbeats")) and
                0 < row["begin"] < row["first"] <= row["end"] and row["heartbeats"] >= 1, "invalid request receipt")
        check_response(row["tokens"], row["done"], n)
    require(max(r["begin"] for r in responses) < min(r["first"] for r in responses), "requests did not overlap")
    latency = [r["first"] - r["begin"] for r in responses]
    return {"mean": Fraction(sum(latency), k), "slowest": Fraction(max(latency))}


def assess(series, length):
    ratios = [pair["B"]/pair["A"] for pair in series]
    threshold = Fraction(98,100) if length == 4096 else Fraction(105,100)
    middle, wins = median(ratios), sum(r < 1 for r in ratios)
    return dict(ratios=[str(r) for r in ratios], median_ratio=str(middle), median_ratio_display=round(float(middle),6),
                wins=wins, passed=middle <= threshold and (length < 4096 or wins == 2))


def score(out):
    frozen = json.loads((out / "http-freeze.json").read_bytes())
    require(frozen["model_files"] == MODEL["files"] and frozen["model_revision"] == MODEL["revision"] and
            frozen["model"] == MODEL["repo"] and
            frozen["inputs"] == inputs(),
            "frozen model, collector or protocol mismatch")
    for arm in "AB":
        record = frozen["arms"][arm]
        check_build(arm,record)
        require(record["go"] == SPEC["go"] and re.fullmatch("[0-9a-f]{64}",record["sha256"]) and
                record["revision"] == SPEC["revisions"][arm] and "cmd/monolith/monolith.go" in record["sources"],
                "invalid binary identity")
    require(len({r["sha256"] for r in frozen["arms"].values()}) == 2 and
            len({r["revision"] for r in frozen["arms"].values()}) == 2, "same arm twice")
    rows = iter(map(json.loads, (out / "http.jsonl").read_bytes().splitlines()))
    previous_time = 0
    samples, refs, observations, raw = [], {}, {}, []
    pids = set()
    parameters = None

    def take(event, **fields):
        nonlocal previous_time
        row = next(rows, None)
        require(isinstance(row,dict) and row["event"] == event and all(row[key] == value for key,value in fields.items())
                and type(row["time_ns"]) is int and row["time_ns"] > previous_time, "unexpected event, clock or order")
        previous_time = row["time_ns"]
        samples.append(row["memory"])
        return row

    samples.append(take("start", freeze=probe.sha(out/"http-freeze.json"))["initial"])
    for wave, order in enumerate(SPEC["waves"]):
        latest = {}
        live = {}
        for arm in order:
            row = take("ready", wave=wave, arm=arm)
            s = check_idle(row["health"])
            require(all(s[key] == 0 for key in ("ticks","submitted","completed","input_tokens","generated_tokens","released"))
                    and type(row["pid"]) is int and row["pid"] > 0 and row["pid"] not in pids, "server not fresh")
            if parameters is None:
                parameters = row["health"]["parameters"]
            require(row["health"]["parameters"] == parameters, "different model size")
            pids.add(row["pid"])
            live[arm] = row["pid"]
            latest[arm] = row["health"]
        for event,n,k in [("warm",8,1), *(("timed",n,k) for n,k in cells(wave))]:
            pair = {}
            for arm in order:
                earliest = previous_time
                row = take(event, wave=wave, arm=arm, length=n, sessions=k, pid=live[arm])
                require(row["before"] == latest[arm] and all(earliest < r["begin"] < r["end"] <= row["time_ns"]
                        for r in row["responses"]), "overlapping groups or discontinuous server counters")
                latest[arm] = row["after"]
                pair[arm] = check_group(row["before"],row["after"],row["responses"],n,k)
                for s, r in enumerate(row["responses"]):
                    result = (r["tokens"],r["done"])
                    require(result == refs.setdefault((n,s),result), "streamed or terminal response mismatch")
                if event == "timed":
                    raw.append(dict(wave=wave, arm=arm, length=n, sessions=k, ticks=row["after"]["stats"]["ticks"]-
                                    row["before"]["stats"]["ticks"], ttft_ns=[r["first"]-r["begin"] for r in row["responses"]]))
            if event == "timed":
                observations.setdefault((n,k), []).append(pair)
        for arm in order:
            row = take("stopped", wave=wave, arm=arm, pid=live[arm], code=0)
            require(row["health"] == latest[arm], "unexpected work before shutdown")
    take("complete")
    require(next(rows,None) is None and all(type(s["free_percent"]) is int and 30 <= s["free_percent"] <= 100 and
            type(s["swapouts"]) is int and s["swapouts"] >= 0 and s["swapouts"] == samples[0]["swapouts"]
            for s in samples), "unexpected event or memory guard failure")
    results = {}
    for (n,k), pairs in observations.items():
        results[f"{n}x{k}"] = {metric:assess([{a:pair[a][metric] for a in "AB"} for pair in pairs],n)
                                for metric in ("mean","slowest")}
    return dict(cells=results, ordered=raw, parity=True, min_free_percent=min(s["free_percent"] for s in samples),
                new_swapouts=0, passed=all(m["passed"] for metrics in results.values() for m in metrics.values()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("arm",choices=["A","B"])
    b.add_argument("revision")
    b.add_argument("builds",type=Path)
    f = sub.add_parser("freeze")
    f.add_argument("builds",type=Path)
    f.add_argument("out",type=Path)
    r = sub.add_parser("run")
    r.add_argument("snapshot",type=Path)
    r.add_argument("builds",type=Path)
    r.add_argument("out",type=Path)
    sub.add_parser("score").add_argument("out",type=Path)
    args = p.parse_args()
    if args.action == "build":
        build(args.arm,args.revision,args.builds)
    elif args.action == "freeze":
        args.out.mkdir(parents=True,exist_ok=True)
        write_new(args.out/"http-freeze.json",prepare_freeze(args.builds))
    elif args.action == "run":
        run(args.snapshot,args.builds,args.out)
    else:
        print(json.dumps(score(args.out),indent=2))


if __name__ == "__main__":
    main()
