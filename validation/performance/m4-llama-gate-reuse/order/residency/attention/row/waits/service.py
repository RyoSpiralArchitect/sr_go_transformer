# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Check sustained local completions without retaining any response content."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from http.client import HTTPConnection
from itertools import groupby
import gzip
import json
import os
from pathlib import Path
import signal
import socket
from statistics import median
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import headroom, reference as ref, report, stream
from order.panel import load, probe, require

FLAGS = """-context 1152 -weight-format q4-mixed -weight-mib 8192 serve
-kv-format f16 -kv-mib 1024 -threads 4 -request-timeout 35m -kernel-workers 4
-max-batch 2 -prefill-chunk 64 -token-budget 64 -stream-buffer 16 -queue 4
-prefix-cache-mib 112 -prefix-cache-tail""".split()
COUNTERS = (
    "submitted",
    "completed",
    "released",
    "input_tokens",
    "generated_tokens",
    "ticks",
    "prefix_hits",
    "prefix_tokens_reused",
)


def identity():
    files = {"Z": HERE.parent / "static/cli", "S": HERE / "cli-s"}
    return {arm: load(path, "result.json")["build"]["binary"] for arm, path in files.items()}


def schedule():
    for a in "SZ":
        yield dict(batch=0, cell="dual", pair=0, kind="warm", arm=a, order="AB")
    for batch in (1, 2):
        for cell in ("single", "dual") if batch == 1 else ("dual", "single"):
            for i in range(1, 7 if cell == "dual" else 5):
                order = "A" if cell == "single" else ("AB", "BA")[((i - 1) // 2 + batch - 1) % 2]
                common = dict(batch=batch, cell=cell, pair=i, order=order)
                for a in "ZS" if (batch + i) % 2 == 0 else "SZ":
                    yield dict(**common, arm=a, kind="mixed")
                if cell == "dual" and i == 3:
                    for a in "SS" if batch == 1 else "ZZ":
                        yield dict(**common, arm=a, kind="control")


def metrics(port):
    c = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request("GET", "/metrics")
        r = c.getresponse()
        require(r.status == 200, "metrics error")
        return {
            k[9:]: int(v)
            for row in r.read().decode().splitlines()
            if row.startswith("monolith_")
            for k, v in [row.split()]
            if v.isdecimal()
        }
    finally:
        c.close()


def read_sse(reader, limit, clock=time.monotonic_ns):
    ids, pieces, received = [], [], []
    done = None
    while line := reader.readline(65537):
        require(done is None, "data after terminal event")
        if line == b": keep-alive\n":
            require(reader.readline(2) == b"\n", "heartbeat")
            continue
        require(line in (b"event: token\n", b"event: done\n"), "unexpected SSE event")
        data = reader.readline(65537)
        require(
            data.startswith(b"data: ")
            and data.endswith(b"\n")
            and len(data) <= 65536
            and reader.readline(2) == b"\n",
            "broken SSE event",
        )
        stamp = clock()
        event = json.loads(data[6:])
        if line == b"event: done\n":
            done = event
        else:
            ids.append(event["token_id"])
            pieces.append(event["text"])
            received.append(stamp)
    end = clock()
    require(0 < len(ids) <= limit and all(type(v) is int and 0 <= v < 128256 for v in ids), "bad IDs")
    require(
        done
        and done["finish_reason"] in ("eos", "length")
        and (len(ids) == limit or done["finish_reason"] == "eos")
        and done
        == dict(
            text="".join(pieces),
            token_ids=ids,
            prompt_tokens=1024,
            completion_tokens=len(ids),
            finish_reason=done["finish_reason"],
        ),
        "token stream differs from completion",
    )
    return dict(
        times=received,
        end=end,
        first=sha256(json.dumps(ids[:8], separators=(",", ":")).encode()).hexdigest(),
        signature=dict(
            completion=len(ids),
            finish=done["finish_reason"],
            ids=sha256(json.dumps(ids).encode()).hexdigest(),
            text=sha256(done["text"].encode()).hexdigest(),
        ),
    )


def request(port, prompt, limit, barrier):
    payload = json.dumps(
        dict(prompt=prompt, stream=True, max_tokens=limit, temperature=0, repeat_penalty=1, seed=1)
    ).encode()
    c = HTTPConnection("127.0.0.1", port, timeout=2130)
    try:
        c.connect()
        barrier.wait(timeout=8)
        c.request("POST", "/v1/completions", payload, {"Content-Type": "application/json"})
        r = c.getresponse()
        require(r.status == 200 and r.getheader("Content-Type") == "text/event-stream", "bad stream headers")
        return read_sse(r, limit)
    finally:
        c.close()


def launch(pool, port, prompts, order, limit, log):
    before = metrics(port)
    start = []
    barrier = threading.Barrier(len(order), action=lambda: start.append(time.monotonic_ns()))
    tasks = [pool.submit(request, port, prompts[p], limit, barrier) for p in order]
    replies = []
    for f in tasks:
        while True:
            try:
                entry = f.result(2 if limit == 1 else 60)
                break
            except FutureTimeout:
                if f.done():
                    entry = f.result()
                    break
                log.save("active")
        entry["times"] = [ns - start[0] for ns in entry["times"]]
        entry["end"] -= start[0]
        replies.append(entry)
    after = metrics(port)
    require(
        after["kernel_workers"] == 4
        and not any(
            after[k]
            for k in ("active", "queue_depth", "admission_used", "kv_reserved_bytes", "computing_sessions")
        ),
        "resources still in use",
    )
    delta = {k: after[k + "_total"] - before[k + "_total"] for k in COUNTERS}
    return dict(
        streams=replies,
        delta=delta,
        kv=after["kv_allocated_bytes"],
        prefix=after["prefix_bytes"],
        workspace=after["workspace_float_bytes"],
    )


def verify(s, meta, seen):
    d = s["delta"]
    n = len(meta["order"])
    cold = meta["kind"] == "prime"
    want = 1 if cold else 8 if meta["kind"] == "warm" else 64
    require(len(s["streams"]) == n and d["submitted"] == d["completed"] == d["released"] == n, "accounting")
    require(
        d["input_tokens"] == (1024 if cold else n)
        and d["prefix_tokens_reused"] == (0 if cold else n * 1023)
        and d["prefix_hits"] == (0 if cold else n),
        "prefix accounting",
    )
    require(
        s["prefix"] == 112 << 20
        and s["prefix"] <= s["kv"] <= 1024 << 20
        and type(s["workspace"]) is int
        and s["workspace"] > 0,
        "storage",
    )
    previous = load(HERE / "live", "result.json")["signatures"]
    main = load(HERE.parent / "static/cli", "result.json")["signature"]
    lengths = []
    for p, r in zip(meta["order"], s["streams"]):
        sig = r["signature"]
        t = r["times"]
        require(
            len(t) == sig["completion"]
            and 0 < len(t) <= want
            and 0 < t[0]
            and t[-1] <= r["end"]
            and all(a < b for a, b in zip(t, t[1:])),
            "bad time",
        )
        require(sig["finish"] == "eos" or (sig["finish"] == "length" and len(t) == want), "length")
        require(all(report.sha(x) for x in (r["first"], sig["ids"], sig["text"])), "digest")
        if not cold:
            require(r["first"] == previous[p][0] and len(t) >= 8, "different first eight IDs")
        if want == 64 and p == "A":
            require(
                sig == {k: main[k] for k in ("completion", "finish", "ids", "text")}, "different CLI output"
            )
        require(seen.setdefault(str(want) + p, sig) == sig, "unstable output")
        lengths.append(len(t))
    require(d["generated_tokens"] == sum(lengths), "generation count")
    if not cold:
        require(max(lengths) <= d["ticks"] <= sum(lengths), "tick accounting")


def stop(proc):
    # One owner reaps each child. On Darwin wait4 reports peak RSS in
    # bytes. Reading it at exit leaves the per-token path untouched.
    if proc.poll() is not None:
        return None
    try:
        proc.send_signal(signal.SIGINT)
        deadline = time.monotonic() + 15
        while proc.returncode is None and time.monotonic() < deadline:
            pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
            if pid:
                proc.returncode = os.waitstatus_to_exitcode(status)
                return usage.ru_maxrss
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


@contextmanager
def serve(folder, arm, exe, model, log):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    addr = f"127.0.0.1:{port}"
    args = [exe, "infer", "local", "-dir", model, *FLAGS, "-addr", addr]
    env = dict(probe.isolated_go_environment(), HF_HUB_OFFLINE="1", GOMAXPROCS="4")
    path = folder / (arm + ".server")
    log.save("load", arm=arm)
    print("loading", arm, flush=True)
    with path.open("xb") as f:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=f, stderr=f, env=env)
        try:
            for _ in range(150):
                require(proc.poll() is None, "server exit")
                if "serving " + addr + " " in path.read_text():
                    try:
                        data = metrics(port)
                    except ConnectionRefusedError:
                        time.sleep(0.1)
                        continue
                    require(
                        data["submitted_total"] == 0 and data["kernel_workers"] == 4, "preexisting requests"
                    )
                    require(proc.poll() is None, "server exited during startup")
                    break
                log.save("loading", arm=arm)
                time.sleep(2)
            else:
                raise ValueError("load timeout")
            log.save("loaded", arm=arm)
            yield port
        finally:
            peak = stop(proc)
        log.save("stopped", arm=arm, code=proc.returncode, peak_rss_bytes=peak)
        require(proc.returncode == 0 and peak and peak > 0, "unclean exit")


def run(folder, model, binaries):
    builds = identity()
    require(all(probe.sha(binaries[k]) == builds[k] for k in "ZS"), "wrong commands")
    initial = ref.preflight(folder, model, ())
    require(initial == headroom.check(folder, 6) and initial["free_percent"] >= 60, "service preflight")
    a = stream.prompt()
    require(a.endswith(" and"), "prompt tail")
    prompts = dict(A=a, B=a[:-4] + " sugar")
    log = ref.Recorder(folder / "journal.jsonl", initial)
    with log.log:
        log.hold(log.save("before", initial=initial, protocol=probe.sha(HERE / "http.md"), builds=builds), 30)
        ports, seen = {}, {}
        # Stop the servers before joining any blocked clients on a guard failure.
        with ThreadPoolExecutor(max_workers=2) as pool, ExitStack() as stack:
            for arm in "SZ":
                ports[arm] = stack.enter_context(serve(folder, arm, binaries[arm], model, log))
                if arm == "S":
                    require(log.last["memory"]["free_percent"] >= 48, "second load guard")
                reply = launch(pool, ports[arm], prompts, "A", 1, log)
                meta = dict(arm=arm, order="A", kind="prime")
                log.save("prime", **meta, result=reply)
                verify(reply, meta, seen)
                if arm == "S":
                    require(log.last["memory"]["free_percent"] >= 48, "second load guard after prime")
                print("primed", arm, flush=True)
            for i, meta in enumerate(schedule(), 1):
                limit = 8 if meta["kind"] == "warm" else 64
                r = launch(pool, ports[meta["arm"]], prompts, meta["order"], limit, log)
                log.save("pulse", **meta, result=r)
                verify(r, meta, seen)
                if i % 4 == 0:
                    print("verified", i, flush=True)
        log.save("after")


def measures(pulse):
    streams = pulse["result"]["streams"]
    times = [r["times"] for r in streams]
    t8 = max(t[7] for t in times)
    gaps = [b - a for t in times for a, b in zip(t, t[1:])]
    result = dict(
        first=max(t[0] for t in times),
        eighth=t8,
        finish=max(s["end"] for s in streams),
        median_gap=median(gaps),
        maximum_gap=max(gaps),
    )
    if all(len(t) == 64 for t in times):
        result["remaining"] = max(t[-1] for t in times) - t8
    return result


def compare(rows):
    groups, controls = [], []
    for (_, _, kind), items in groupby(rows, lambda v: (v["batch"], v["pair"], v["kind"])):
        x, y = items
        require(x["order"] == y["order"], "different client order")
        if kind == "control":
            controls.append(dict(arm=x["arm"], ratio=measures(y)["finish"] / measures(x)["finish"]))
        else:
            require({x["arm"], y["arm"]} == {"Z", "S"}, "wrong policies")
            groups.append((x["batch"], {v["arm"]: measures(v) for v in (x, y)}))
    from order.residency.attention.row.waits import matched

    results = matched.comparison(groups, "SZ")
    arms = {}
    for arm in "ZS":
        pulses = [r for r in rows if r["kind"] == "mixed" and r["arm"] == arm]
        replies = [s for r in pulses for s in r["result"]["streams"]]
        gaps = [b - a for s in replies for a, b in zip(s["times"], s["times"][1:])]
        ticks = sum(r["result"]["delta"]["ticks"] for r in pulses)
        count = sum(len(r["times"]) for r in replies)
        arms[arm] = dict(
            pulses=len(pulses),
            streams=len(replies),
            ticks=ticks,
            paired=count - ticks,
            tokens=count,
            elapsed_ns=sum(measures(r)["finish"] for r in pulses),
            gaps=report.parent.distribution(gaps),
            medians_ns={k: median(g[arm][k] for _, g in groups) for k in results},
        )
    return dict(arms=arms, comparisons=results, controls=controls)


def score(folder):
    raw = folder / "journal.jsonl"
    with raw.open() if raw.is_file() else gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        rows = list(map(json.loads, f))
    reader = report.parent.GuardedJournal(rows)
    require(
        reader.initial == headroom.check(folder, 6)
        and reader.initial["free_percent"] >= 60
        and rows[0]["protocol"] == probe.sha(HERE / "http.md")
        and rows[0]["builds"] == identity(),
        "service build",
    )
    reader.hold(30)
    following = {a["offset"]: b["event"] for a, b in zip(rows, rows[1:])}

    def take(name, **expected):
        # The actor can emit any number of host samples during setup.
        while True:
            event = following.get(reader.last)
            if event == "active":
                reader.take("active")
            elif event == "loading" and name == "loaded":
                reader.take("loading", arm=expected["arm"])
            else:
                return reader.take(name, **expected)

    seen = {}
    for arm in "SZ":
        reader.take("load", arm=arm)
        loaded = take("loaded", arm=arm)
        meta = dict(arm=arm, order="A", kind="prime")
        row = take("prime", **meta)
        if arm == "S":
            require(
                min(loaded["memory"]["free_percent"], row["memory"]["free_percent"]) >= 48, "load headroom"
            )
        verify(row["result"], meta, seen)
    pulses = []
    for meta in schedule():
        row = take("pulse", **meta)
        verify(row["result"], meta, seen)
        pulses.append(row)
    rss = {}
    for arm in "ZS":
        peak = reader.take("stopped", arm=arm, code=0)["peak_rss_bytes"]
        require(type(peak) is int and peak > 0, "missing process RSS")
        rss[arm] = peak
    reader.take("after")
    env = reader.finish()
    env.pop("loading_swapouts")
    require(len(pulses) == 46, "launch count")
    obs = [r for r in pulses if r["kind"] != "warm"]
    return dict(
        environment=env,
        signatures=seen,
        pulses=len(pulses),
        streams=sum(len(r["order"]) for r in pulses),
        peak_rss_bytes=rss,
        tokens=sum(r["result"]["delta"]["generated_tokens"] for r in pulses),
        high_water={
            a: {
                key: max(r["result"][key] for r in pulses if r["arm"] == a)
                for key in ("workspace", "kv", "prefix")
            }
            for a in "ZS"
        },
        cells={c: compare([r for r in obs if r["cell"] == c]) for c in ("single", "dual")},
    )


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    if len(sys.argv) > 2:
        model, z, s = (Path(v).resolve() for v in sys.argv[2:])
        run(folder, model, {"Z": z, "S": s})
    print(json.dumps(score(folder), indent=2))
