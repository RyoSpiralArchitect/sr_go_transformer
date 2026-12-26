# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Time fresh CLI processes, including local model loading and prefill."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from order.residency.attention.confirm.cli import prepare
from order.residency import collect
from order.panel import FILES, check, host, probe, require, load, wait_for_memory

HERE = prepare.HERE
ORDERS = ("MF", "FM")


def initial_response():
    with (HERE / "interrupted/journal.jsonl").open() as f:
        return next(r for r in map(json.loads, f) if r["event"] == "completion")["raw"]


def recovered(rows):
    last = rows[-13:]
    return (
        len(last) == 13
        and last[-1]["offset"] - last[0]["offset"] >= 60_000_000_000
        and min(r["memory"]["free_percent"] for r in last) >= 50
    )


def recover(save, arm):
    rows = []
    start = time.monotonic_ns()
    while time.monotonic_ns() - start < 600_000_000_000:
        rows.append(save("recovery", arm=arm))
        if recovered(rows):
            return
        time.sleep(5)
    raise ValueError("insufficient recovery before CLI")


def output(data):
    v = json.loads(data)
    require(
        set(v) == {"text", "token_ids", "prompt_tokens", "completion_tokens", "finish_reason"}, "CLI schema"
    )
    require(
        v["prompt_tokens"] == 1024 and 2 <= len(v["token_ids"]) == v["completion_tokens"] <= 64, "CLI lengths"
    )
    require(
        isinstance(v["text"], str) and all(type(t) is int and 0 <= t < 128256 for t in v["token_ids"]),
        "CLI output",
    )
    require(
        v["finish_reason"] == "eos" or (v["finish_reason"] == "length" and v["completion_tokens"] == 64),
        "stop reason",
    )
    return dict(
        prompt=v["prompt_tokens"],
        completion=v["completion_tokens"],
        finish=v["finish_reason"],
        raw=sha256(data).hexdigest(),
        text=sha256(v["text"].encode()).hexdigest(),
        ids=sha256(json.dumps(v["token_ids"]).encode()).hexdigest(),
    )


def invoke(folder, model, arm, save, env):
    root = folder.parent
    args = [root / arm, "infer", "local", "-dir", model, *prepare.FLAGS, "-prompt-file", root / "prompt.txt"]
    path = folder / (arm + ".output")
    with path.open("xb") as stdout, (folder / (arm + ".errors")).open("xb") as stderr:
        start = time.monotonic_ns()
        child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, env=env)
        try:
            next_check = start + 2_000_000_000
            while True:
                pid, status, usage = os.wait4(child.pid, os.WNOHANG)
                now = time.monotonic_ns()
                if pid:
                    child.returncode = os.waitstatus_to_exitcode(status)
                    break
                if now >= next_check:
                    save("running", arm=arm)
                    # The pinned 1,024-token prompt export took over 1,100 s.
                    require(now - start <= 5_400_000_000_000, "CLI timeout")
                    next_check = now + 2_000_000_000
                time.sleep(0.01)
        finally:
            if child.returncode is None and child.poll() is None:
                child.terminate()
                try:
                    child.wait(10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    return dict(
        exit=child.returncode,
        ns=now - start,
        user_s=usage.ru_utime,
        system_s=usage.ru_stime,
        peak_rss_bytes=usage.ru_maxrss,
        major_faults=usage.ru_majflt,
        block_inputs=usage.ru_inblock,
    )


def run(root, model, batch):
    require(batch in (1, 2), "unknown pass")
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "expected M4")
    folder = root / str(batch)
    collect.stable(folder)
    config = load(HERE, "config.json")
    require(
        config == load(root, "config.json") and config["flags"] == prepare.FLAGS, "wrong generation setup"
    )
    require(all(config["builds"][a]["binary"] == probe.sha(root / a) for a in "MF"), "wrong CLI")
    require(probe.sha(root / "prompt.txt") == config["prompt_sha256"], "wrong prompt")
    require(all(probe.sha(model / name) == digest for name, digest in FILES.items()), "wrong local model")
    env = probe.isolated_go_environment()
    initial = wait_for_memory()
    start = time.monotonic_ns()
    reference = (root / "1/M.output").read_bytes() if batch == 2 else None
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, collect.settle.AC)
            return row

        save("before", initial=initial, batch=batch, config=probe.sha(HERE / "config.json"))
        for arm in ORDERS[batch - 1]:
            print("waiting for memory", batch, arm, flush=True)
            recover(save, arm)
            require(save("start", arm=arm)["memory"]["free_percent"] >= 50, "lost CLI headroom")
            print("starting", batch, arm, flush=True)
            usage = invoke(folder, model, arm, save, env)
            save("exit", arm=arm, usage=usage)
            require(usage["exit"] == 0, "generation failed")
            data = (folder / (arm + ".output")).read_bytes()
            summary = output(data)
            save("completion", arm=arm, **summary)
            require(summary["raw"] == initial_response(), "first response drift")
            if reference is None:
                reference = data
            require(data == reference, "different generated response")
            print("complete", batch, arm, round(usage["ns"] / 1e9, 3), summary["completion"], flush=True)
        save("after")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), int(sys.argv[3]))
