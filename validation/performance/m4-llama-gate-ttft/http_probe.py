# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Time ordinary offline loopback completions from a client-side barrier."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time

CLOCK = time.monotonic_ns
FLAGS = """-context 1152 -weight-format q4-mixed -weight-mib 8192 serve
-kv-format f16 -kv-mib 1024 -threads 4 -request-timeout 35m -kernel-workers 4
-max-batch 2 -token-budget 64 -stream-buffer 16 -queue 4""".split()
COUNTERS = ("submitted", "completed", "released", "generated_tokens", "input_tokens",
            "ticks", "prefix_tokens_reused", "prefix_hits", "gc_cycles")
OLD = {"A": "2f5455b416315694307170b48c3b92c6890499e779595d63881a9172d46e359c",
       "B": "50b0258e555fbc9c87918a7ba78aac627995fd7a3ae76ccc38447ff127552205"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def emit(**row):
    print(json.dumps(row, separators=(",", ":"), sort_keys=True), flush=True)


def prompts(path, n):
    corpus = json.loads(path.read_text())
    text = " ".join(d["text"] for d in corpus["evaluation_documents"])
    base = " ".join(((text + " ") * 8).split()[:872])
    require(sha256((base + " and").encode()).hexdigest() ==
            "a1d7296f1dd329204547de37a7989582db3ee20df9ccd1a45b9aa186504c2e09",
            "corpus changed")
    if n != 1024:
        # Tokenizer-verified prefixes of the same evaluation document.
        words, pad = {16: (12, 0), 64: (53, 1), 128: (106, 0)}[n]
        base = " ".join(base.split()[:words]) + " and" * pad
    return dict(A=base + " and", B=base + " sugar")


def metrics(port):
    c = HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        c.request("GET", "/metrics")
        r = c.getresponse()
        require(r.status == 200, "metrics failed")
        result = {}
        for line in r.read().decode().splitlines():
            fields = line.split()
            if len(fields) == 2 and fields[0].startswith("monolith_") and fields[1].isdecimal():
                result[fields[0][9:]] = int(fields[1])
        return result
    finally:
        c.close()


def terminate(proc):
    if proc.poll() is not None:
        return None
    proc.send_signal(signal.SIGINT)
    deadline = time.monotonic() + 15
    try:
        while time.monotonic() < deadline:
            pid, code, usage = os.wait4(proc.pid, os.WNOHANG)
            if pid:
                proc.returncode = os.waitstatus_to_exitcode(code)
                return usage.ru_maxrss
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


@contextmanager
def serve(exe, model, folder, arm, chunk, prefix):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    addr = "127.0.0.1:" + str(port)
    args = [exe, "infer", "local", "-dir", model, *FLAGS, "-addr", addr,
            "-prefill-chunk", str(chunk)]
    if prefix:
        args += ["-prefix-cache-mib", "112", "-prefix-cache-tail"]
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}
    env.update(HF_HUB_OFFLINE="1", GOMAXPROCS="4")
    path = folder / (arm + ".server")
    with path.open("xb") as log:
        begin = CLOCK()
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env)
        try:
            while CLOCK() - begin < 300_000_000_000:
                require(proc.poll() is None, "server exited during startup")
                if "serving " + addr + " " in path.read_text():
                    try:
                        initial = metrics(port)
                    except ConnectionRefusedError:
                        time.sleep(0.05)
                        continue
                    require(initial["submitted_total"] == 0 and initial["kernel_workers"] == 4,
                            "unexpected server")
                    break
                time.sleep(0.1)
            else:
                raise TimeoutError("server startup")
            emit(arm=arm, load_ns=CLOCK()-begin, chunk=chunk, prefix=prefix,
                 binary=sha256(exe.read_bytes()).hexdigest())
            yield port
        finally:
            peak = terminate(proc)
            emit(arm=arm, peak_rss_bytes=peak, code=proc.returncode)
        require(peak and proc.returncode == 0, "server shutdown failed")


def request(port, prompt, n, limit, barrier):
    body = json.dumps(dict(prompt=prompt, stream=True, max_tokens=limit,
                           temperature=0, repeat_penalty=1, seed=1)).encode()
    c = HTTPConnection("127.0.0.1", port, timeout=2120)
    try:
        c.connect()
        barrier.wait(timeout=8)
        c.request("POST", "/v1/completions", body, {"Content-Type": "application/json"})
        r = c.getresponse()
        require(r.status == 200 and r.getheader("Content-Type") == "text/event-stream",
                "stream headers")
        done = None
        ids, pieces, received = [], [], []
        while line := r.readline(65537):
            require(done is None, "content after terminal event")
            if line == b": keep-alive\n":
                require(r.readline(2) == b"\n", "heartbeats")
                continue
            require(line in (b"event: token\n", b"event: done\n"), "bad SSE event")
            data = r.readline(65537)
            require(data.startswith(b"data: ") and data.endswith(b"\n")
                    and len(data) <= 65536 and r.readline(2) == b"\n", "short SSE record")
            stamp = CLOCK()
            value = json.loads(data[6:])
            if line == b"event: done\n":
                done = value
            else:
                received.append(stamp)
                ids.append(value["token_id"])
                pieces.append(value["text"])
        end = CLOCK()
        require(0 < len(ids) <= limit and
                all(type(i) is int and 0 <= i < 128256 for i in ids), "bad token IDs")
        require(done and done["finish_reason"] in ("eos", "length")
                and (len(ids) == limit or done["finish_reason"] == "eos")
                and done == dict(text="".join(pieces), token_ids=ids, prompt_tokens=n,
                                 completion_tokens=len(ids), finish_reason=done["finish_reason"]),
                "stream differs from completion")
        return dict(times=received, end=end, finish=done["finish_reason"],
                    first=sha256(json.dumps(ids[:8], separators=(",", ":")).encode()).hexdigest(),
                    ids=sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest(),
                    text=sha256(done["text"].encode()).hexdigest())
    finally:
        c.close()


def schedules(order, n, wave, suite):
    if suite == "cache":
        for arm in order:
            yield arm, "prepare", -1, "AB", 8
        for count, rounds, kind in ((8, 8, "warm"), (64, 2, "sustained")):
            for r in range(rounds):
                dual = ("AB", "BA")[(r//2 + wave) % 2]
                for cohort in (["A", dual] if (r + wave) % 2 else [dual, "A"]):
                    for arm in (order if r % 2 == 0 else order[::-1]):
                        yield arm, kind, r, cohort, count
    elif suite in ("cold", "long"):
        total = 4 if suite == "cold" else 1
        for r in range(total):
            cohorts = ["A", ("AB", "BA")[(r//2 + wave) % 2]]
            if suite == "long":
                cohorts = cohorts[1:]
            for cohort in (cohorts if (r + wave) % 2 else cohorts[::-1]):
                for arm in (order if r % 2 == 0 else order[::-1]):
                    yield arm, "cold", r, cohort, 8
    else:
        raise ValueError(suite)


def run(model, corpus, folder, bins, order, wave, suite, n, chunk):
    seen = {}
    inputs = prompts(corpus, n)
    ports = {}
    require(len(order) == 2 and len(set(order)) == 2 and order.isascii() and order.isalpha(), "two distinct builds required")
    require(suite != "cache" or n == 1024, "expected the pinned long input")
    require(wave in (0, 1) and suite in ("cache", "cold", "long"), "unknown wave or suite")
    with ExitStack() as stack, ThreadPoolExecutor(2) as pool:
        def collect(arm, kind, pair, cohort, limit):
            port = ports[arm]
            before = metrics(port)
            start = []
            barrier = threading.Barrier(len(cohort), action=lambda: start.append(CLOCK()))
            jobs = [pool.submit(request, port, inputs[p], n, limit, barrier) for p in cohort]
            responses = [j.result() for j in jobs]
            for p, r in zip(cohort, responses):
                r["times"] = [t-start[0] for t in r["times"]]
                r["end"] -= start[0]
                signature = tuple(r[k] for k in ("finish", "ids", "text"))
                require(seen.setdefault((p, limit), signature) == signature, "changed output")
                if n == 1024:
                    require(len(r["times"]) >= 8 and r["first"] == OLD[p], "first eight changed")
            after = metrics(port)
            require(after["kernel_workers"] == 4 and not any(after[k] for k in
                    ("active", "queue_depth", "admission_used", "kv_reserved_bytes",
                     "computing_sessions", "rejected_total", "canceled_total", "failed_total")),
                    "resource or admission error")
            delta = {k: after[k+"_total"]-before[k+"_total"] for k in COUNTERS}
            hits = 0 if kind == "cold" else len(cohort)
            require(delta["submitted"] == delta["completed"] == delta["released"] == len(cohort)
                    and delta["generated_tokens"] == sum(len(r["times"]) for r in responses)
                    and delta["prefix_hits"] == hits
                    and delta["prefix_tokens_reused"] == (n-1)*hits
                    and delta["input_tokens"] == n*len(cohort) - (n-1)*hits,
                    "counter mismatch")
            require(after["prefix_bytes"] == (112 << 20 if suite == "cache" else 0)
                    and after["workspace_float_bytes"] > 0
                    and after["prefix_bytes"] <= after["kv_allocated_bytes"] <= 1024 << 20,
                    "storage mismatch")
            emit(arm=arm, kind=kind, pair=pair, cohort=cohort, limit=limit, n=n, chunk=chunk,
                 wave=wave, streams=responses, delta=delta, workspace=after["workspace_float_bytes"],
                 kv=after["kv_allocated_bytes"], prefix=after["prefix_bytes"])

        for arm in order:
            ports[arm] = stack.enter_context(serve(bins / arm, model, folder, arm, chunk, suite == "cache"))
            if suite != "long":
                collect(arm, "cold", -1, "A", 8)
        for args in schedules(order, n, wave, suite):
            collect(*args)
    emit(complete=True, wave=wave, suite=suite, order=order, n=n, chunk=chunk)


if __name__ == "__main__":
    model, corpus, output, bins, order, wave, suite, n, chunk = sys.argv[1:]
    run(Path(model), Path(corpus), Path(output), Path(bins), order, int(wave),
        suite, int(n), int(chunk))
