#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and measure pinned Qwen revisions with identical resident FP16 KV."""

import argparse
from contextlib import ExitStack, contextmanager
from fractions import Fraction
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import platform
import re
import shutil
from statistics import median
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "m4-qwen-decode-control-20261204" / "samekv"
spec = importlib.util.spec_from_file_location("qwen_fixed_kv", OLD / "collect.py")
original = importlib.util.module_from_spec(spec)
spec.loader.exec_module(original)
prior, probe, require = original.prior, original.probe, original.require

BASELINE = "b972c56a130a5f39006709e110c0e331fa54093f"
HOST = ("Darwin", "arm64", "Apple M4")
PREFIX = 1024
ORDERS = {
    1: ("AB", "BA", "AA", "BA", "AB", "BB", "BA", "AB", "AB", "BA"),
    2: ("BA", "AB", "AB", "BA"),
}
MIN_FREE_PERCENT = 30


def revisions():
    pins = json.loads((HERE / "candidate.json").read_bytes())
    candidate = pins["candidate"]
    require(pins["baseline"] == BASELINE, "wrong baseline")
    require(re.fullmatch(r"[0-9a-f]{40}", candidate) and candidate != BASELINE,
            "candidate must be a distinct full Git revision")
    return {"A": BASELINE, "B": candidate}


def fixture_sha():
    files = (Path(original.__file__), OLD / "fixture.go.txt",
             original.PRIOR / "resident_test.go.txt")
    return sha256("".join(probe.sha(path) for path in files).encode()).hexdigest()


@contextmanager
def staged_sources(revision):
    archive = subprocess.check_output(
        ["git", "archive", revision, "--", "cmd/monolith", "go.mod", "go.sum"],
        cwd=original.ROOT,
    )
    with TemporaryDirectory() as workspace, tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        src = Path(workspace)
        for member in tar:
            if member.isfile():
                path = src / member.name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(tar.extractfile(member).read())
        sources = prior.all_digests(src)
        original.fixture(src / "cmd/monolith", "A")
        compiled = sha256(json.dumps(prior.all_digests(src), sort_keys=True).encode()).hexdigest()
        yield src, dict(revision=revision, go=prior.VERSION, fixture_sha256=fixture_sha(),
                        sources=sources, compiled_sha256=compiled)


def build(arm, builds, go="go"):
    revision = revisions()[arm]
    env = dict(probe.isolated_go_environment(), GOOS="darwin", GOARCH="arm64", GOARM64="v8.0")
    require(probe.command(go, "version", env=env) == prior.VERSION, "use the pinned Go toolchain")
    exe = builds / arm / "resident"
    exe.parent.mkdir(parents=True)
    with staged_sources(revision) as (src, record):
        subprocess.run([go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", exe, "./cmd/monolith"],
                       cwd=src, env=env, check=True)
    prior.save(builds / f"{arm}.json", dict(record, binary_sha256=probe.sha(exe)))


def manifests(folder, *, verify_sources=False, verify_binaries=False):
    records = {}
    for arm, revision in revisions().items():
        record = json.loads((folder / f"{arm}.json").read_bytes())
        require(record["revision"] == revision and record["go"] == prior.VERSION and
                record["fixture_sha256"] == fixture_sha(), f"wrong {arm} build identity")
        digests = [record["binary_sha256"], record["compiled_sha256"], *record["sources"].values()]
        require(record["sources"] and all(re.fullmatch(r"[0-9a-f]{64}", d) for d in digests),
                f"malformed {arm} build digests")
        if verify_sources:
            with staged_sources(revision) as (_, expected):
                require(all(record[k] == v for k, v in expected.items()), f"wrong {arm} source tree")
        if verify_binaries:
            require(probe.sha(folder / arm / "resident") == record["binary_sha256"],
                    f"wrong {arm} resident binary")
        records[arm] = record
    require(records["A"]["binary_sha256"] != records["B"]["binary_sha256"], "identical binaries")
    return records


def cells():
    snapshots = json.loads((OLD / "result.json").read_bytes())["cells"]
    for sessions, orders in ORDERS.items():
        name = f"{PREFIX}x{sessions}"
        endpoint, signature, prompt = original.anchor(sessions, PREFIX)
        yield name, sessions, orders, endpoint, signature, prompt, snapshots[name]["snapshot_sha256"]


def header(out):
    inputs = original.inputs()
    for path in (Path(__file__), HERE / "candidate.json", OLD / "result.json"):
        inputs[str(path.relative_to(original.ROOT))] = probe.sha(path)
    return dict(inputs=inputs, orders={str(n): list(orders) for n, orders in ORDERS.items()},
                prefix=PREFIX, mode="isolated", host=list(HOST), go=prior.VERSION,
                model={key: prior.MODEL[key] for key in ("repo", "revision", "files")},
                manifests={arm: probe.sha(out / f"{arm}.json") for arm in "AB"})


def check_memory(memory, initial):
    free, swapouts = memory["free_percent"], memory["swapouts"]
    require(type(free) is int and MIN_FREE_PERCENT <= free <= 100 and
            type(swapouts) is int and swapouts >= 0 and swapouts == initial["swapouts"],
            "memory guard")


def check_ready(reply, pids):
    pid = reply["pid"]
    require(reply["ready"] is True and reply["instrumented"] is False and
            reply["format"] == "f16" and reply["workers"] == 4 and
            reply["shape"] == [24, 896, 14, 2, 64] and type(pid) is int and
            pid > 0 and pid not in pids, "wrong resident configuration")
    pids.add(pid)


def check_export(reply, endpoint, prompt, digest):
    require(reply["endpoint"] == endpoint and reply["file_sha256"] == digest and
            reply["prepare"]["prompt_sha256"] == prompt, "canonical export mismatch")


def check_sample(reply, signature):
    times = reply["decode_ns"]
    require(reply["signature"] == signature and len(times) == 7 and
            all(type(value) is int and value > 0 for value in times), "isolated decode witness mismatch")
    return times


def run(snapshot, builds, out):
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), cpu) == HOST, "requires Apple M4")
    manifests(builds, verify_sources=True, verify_binaries=True)
    out.mkdir()
    for arm in "AB":
        shutil.copyfile(builds / f"{arm}.json", out / f"{arm}.json")
    canonical = out / "snapshots"
    canonical.mkdir()
    anchors = list(cells())

    with (out / "fixed.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as model:
        initial = probe.memory()
        pids = set()

        def emit(event, **fields):
            memory = probe.memory()
            print(json.dumps(dict(event=event, time_ns=time.monotonic_ns(), memory=memory, **fields),
                             separators=(",", ":"), allow_nan=False), file=journal)
            check_memory(memory, initial)

        check_memory(initial, initial)
        emit("start", initial=initial, **header(out))
        prior.stage(snapshot, Path(model), prior.MODEL["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=model,
                   MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS), MONOLITH_FIXED_SNAPSHOTS=str(canonical))

        def resident(stack, label, arm):
            logfile = stack.enter_context((out / f"{label}.log").open("xb"))
            child = prior.Resident(builds / arm / "resident", env, logfile)
            stack.callback(child.stop)
            reply = child.receive(240)
            emit("ready", label=label, arm=arm, reply=reply)
            require(reply["pid"] == child.proc.pid, "wrong resident PID")
            check_ready(reply, pids)
            return child

        def finish(label, child):
            reply = child.request("quit")
            code = child.proc.wait(30)
            emit("exit", label=label, reply=reply, code=code)
            require(reply == {"stopped": True} and code == 0, "unclean resident exit")

        with ExitStack() as stack:
            builder = resident(stack, "builder", "A")
            for name, sessions, _, endpoint, _, prompt, digest in anchors:
                request = json.dumps(dict(op="export", sessions=sessions, prefix=PREFIX)).encode()
                builder.proc.stdin.write(request + b"\n")
                builder.proc.stdin.flush()
                reply = builder.receive(1800)
                emit("export", cell=name, reply=reply)
                check_export(reply, endpoint, prompt, digest)
                require(probe.sha(canonical / f"{sessions}-{PREFIX}.bin") == digest,
                        "wrong canonical snapshot bytes")
            finish("builder", builder)

        with ExitStack() as stack:
            workers = {arm: resident(stack, arm, arm) for arm in "AB"}
            for name, sessions, orders, endpoint, signature, _, digest in anchors:
                for arm, child in workers.items():
                    reply = child.request("load", sessions=sessions, prefix=PREFIX, ids=signature["ids"])
                    emit("load", cell=name, arm=arm, reply=reply)
                    require(reply == dict(file_sha256=digest, endpoint=endpoint), "wrong initial KV")
                    reply = child.request("isolated")
                    emit("warm", cell=name, arm=arm, reply=reply)
                    check_sample(reply, signature)
                for pair, order in enumerate(orders, 1):
                    for slot, arm in enumerate(order, 1):
                        reply = workers[arm].request("isolated")
                        emit("timed", cell=name, pair=pair, slot=slot, arm=arm, reply=reply)
                        check_sample(reply, signature)
                    print(f"fixed {name} pair {pair}/{len(orders)} complete", flush=True)
                for arm, child in workers.items():
                    reply = child.request("verify")
                    emit("verify", cell=name, arm=arm, reply=reply)
                    require(reply == endpoint, "parent KV changed")
            for arm, child in workers.items():
                finish(arm, child)
        emit("complete")


def summarize(sessions, orders, steps):
    timings = [[sum(slot) for slot in pair] for pair in steps]
    mixed = {"AB": [], "BA": []}
    controls = {}
    for order, times in zip(orders, timings):
        if order in mixed:
            mixed[order].append(Fraction(times[order.index("B")], times[order.index("A")]))
        else:
            controls[order] = str(Fraction(times[1], times[0]))
    ratios = mixed["AB"] + mixed["BA"]
    by_order = {order: median(values) for order, values in mixed.items()}
    middle = median(ratios)
    wins = sum(value < 1 for value in ratios)
    if sessions == 1:
        passed = middle <= Fraction(98, 100) and all(value <= 1 for value in by_order.values()) and wins >= 6
    else:
        passed = middle <= Fraction(105, 100)
    return dict(passed=passed, orders=list(orders), median_ratio=str(middle), wins=wins,
                ratios_by_order={order: [str(value) for value in values] for order, values in mixed.items()},
                median_by_order={order: str(value) for order, value in by_order.items()},
                same_arm_ratios=controls, measurements_ns=timings, decode_steps_ns=steps)


def score(out):
    manifests(out)
    journal = out / "fixed.jsonl"
    rows = iter(map(json.loads, journal.read_bytes().splitlines()))
    last = 0
    observations = []
    pids = set()

    def take(event, **fields):
        nonlocal last
        row = next(rows, None)
        require(row and row.get("event") == event and all(row.get(k) == v for k, v in fields.items()) and
                type(row.get("time_ns")) is int and row["time_ns"] > last, f"unexpected {event} {fields}")
        observations.append(row["memory"])
        last = row["time_ns"]
        return row

    start = take("start", **header(out))
    anchors = list(cells())
    check_ready(take("ready", label="builder", arm="A")["reply"], pids)
    for name, _, _, endpoint, _, prompt, digest in anchors:
        check_export(take("export", cell=name)["reply"], endpoint, prompt, digest)
    take("exit", label="builder", reply={"stopped": True}, code=0)
    for arm in "AB":
        check_ready(take("ready", label=arm, arm=arm)["reply"], pids)

    stats = {}
    for name, sessions, orders, endpoint, signature, _, digest in anchors:
        for arm in "AB":
            take("load", cell=name, arm=arm, reply=dict(file_sha256=digest, endpoint=endpoint))
            check_sample(take("warm", cell=name, arm=arm)["reply"], signature)
        steps = []
        for pair, order in enumerate(orders, 1):
            slots = []
            for slot, arm in enumerate(order, 1):
                row = take("timed", cell=name, pair=pair, slot=slot, arm=arm)
                slots.append(check_sample(row["reply"], signature))
            steps.append(slots)
        for arm in "AB":
            take("verify", cell=name, arm=arm, reply=endpoint)
        stats[name] = summarize(sessions, orders, steps)

    for arm in "AB":
        take("exit", label=arm, reply={"stopped": True}, code=0)
    end = take("complete")
    require(next(rows, None) is None, "unexpected trailing events")
    observations.append(start["initial"])
    for observation in observations:
        check_memory(observation, start["initial"])
    return dict(passed=all(cell["passed"] for cell in stats.values()), exact=True, cells=stats,
                journal_sha256=probe.sha(journal), start_ns=start["time_ns"], end_ns=end["time_ns"],
                min_free_percent=min(m["free_percent"] for m in observations), swapouts_delta=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    prep, live, offline, source_check = [
        actions.add_parser(command) for command in ("build", "run", "score", "verify-sources")
    ]
    prep.add_argument("arm", choices=("A", "B"))
    prep.add_argument("builds", type=Path)
    prep.add_argument("--go", default="go")
    for name in ("snapshot", "builds", "out"):
        live.add_argument(name, type=Path)
    offline.add_argument("out", type=Path)
    source_check.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        go = str(Path(args.go).resolve()) if "/" in args.go else args.go
        build(args.arm, args.builds.resolve(), go)
    elif args.action == "run":
        run(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
    elif args.action == "score":
        print(json.dumps(score(args.out.resolve()), indent=2))
    else:
        records = manifests(args.out.resolve(), verify_sources=True)
        print(json.dumps({arm: record["compiled_sha256"] for arm, record in records.items()}, indent=2))


if __name__ == "__main__":
    main()
