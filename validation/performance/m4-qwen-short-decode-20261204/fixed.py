#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Run a singleton Qwen scope comparison from the archived canonical KV."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "m4-qwen-decode-control-20261204" / "samekv"
spec = importlib.util.spec_from_file_location("qwen_fixed_kv", OLD / "collect.py")
original = importlib.util.module_from_spec(spec)
spec.loader.exec_module(original)
prior, probe, require = original.prior, original.probe, original.require
ORDERS = ("AB", "BA", "AA", "BA", "AB", "BB", "BA", "AB", "AB", "BA")
PREFIX = 1024
CANDIDATE = json.loads((HERE / "candidate.json").read_bytes())["revision"]


def check_builds(builds):
    builds_record = {}
    for arm in "AB":
        paths = (builds / f"{arm}.json", builds / arm / "resident")
        record = json.loads(paths[0].read_bytes())
        require(record["binary_sha256"] == probe.sha(paths[1]) and record["go"] == prior.VERSION,
                "resident binary mismatch")
        builds_record[arm] = record
    require(builds_record["A"] == json.loads((OLD / "A.json").read_bytes()), "not the canonical A build")
    require(builds_record["A"]["binary_sha256"] != builds_record["B"]["binary_sha256"], "identical builds")
    require(builds_record["B"]["fixture_sha256"] == fixture_sha() and
            builds_record["B"]["revision"] == CANDIDATE, "wrong fixture or candidate identity")
    return builds_record


def fixture_sha():
    sources = (OLD / "fixture.go.txt", OLD / "collect.py", original.PRIOR / "resident_test.go.txt")
    return sha256("".join(probe.sha(p) for p in sources).encode()).hexdigest()


def snapshot_sha():
    return json.loads((OLD / "result.json").read_bytes())["cells"]["1024x1"]["snapshot_sha256"]


def build(revision, builds):
    require(revision == CANDIDATE, "wrong candidate revision")
    env = probe.isolated_go_environment()
    require(probe.command("go", "version", env=env) == prior.VERSION, "use the pinned Go toolchain")
    exe = builds / "B" / "resident"
    exe.parent.mkdir()
    with TemporaryDirectory() as workspace:
        package = Path(workspace) / "cmd/monolith"
        package.mkdir(parents=True)
        names = subprocess.check_output(
            ["git","ls-tree","-r","--name-only",revision,"--","cmd/monolith","go.mod","go.sum"],
            cwd=original.ROOT, text=True).splitlines()
        for name in names:
            (Path(workspace) / name).write_bytes(subprocess.check_output(
                ["git","show",f"{revision}:{name}"], cwd=original.ROOT))
        sources = prior.all_digests(Path(workspace))
        original.fixture(package, "A")
        staged = prior.all_digests(Path(workspace))
        subprocess.run(["go","test","-c","-trimpath","-buildvcs=false","-o",exe,"./cmd/monolith"],
                       cwd=workspace, env=env, check=True)
    prior.save(builds/"B.json", dict(revision=revision, go=prior.VERSION,
               fixture_sha256=fixture_sha(), sources=sources,
               compiled_sha256=sha256(json.dumps(staged,sort_keys=True).encode()).hexdigest(),
               binary_sha256=probe.sha(exe)))


def run(snapshot, builds, out):
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(),platform.machine(),cpu) == ("Darwin","arm64","Apple M4"), "requires Apple M4")
    records = check_builds(builds)
    out.mkdir()
    for arm in "AB":
        shutil.copyfile(builds/f"{arm}.json", out/f"{arm}.json")
    canonical = out / "snapshots"
    canonical.mkdir()
    endpoint, signature, prompt = original.anchor(1, PREFIX)

    with (out/"fixed.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as model:
        initial = probe.memory()

        def emit(event, **fields):
            memory = probe.memory()
            print(json.dumps(dict(event=event,time_ns=time.monotonic_ns(),memory=memory,**fields),
                             separators=(",",":")), file=journal)
            require(memory["free_percent"] >= 30 and memory["swapouts"] == initial["swapouts"], "memory guard")

        emit("start", driver=probe.sha(Path(__file__)), fixture=fixture_sha(), orders=ORDERS,
             manifests={arm:probe.sha(out/f"{arm}.json") for arm in records}, initial=initial,
             model=prior.MODEL["files"])
        prior.stage(snapshot, Path(model), prior.MODEL["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=model,
                   MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS), MONOLITH_FIXED_SNAPSHOTS=str(canonical))

        def resident(stack, label, arm):
            logfile = stack.enter_context((out/f"{label}.log").open("xb"))
            child = prior.Resident(builds/arm/"resident", env, logfile)
            stack.callback(child.stop)
            reply = child.receive(240)
            require(reply["pid"] == child.proc.pid, "wrong resident")
            emit("ready", label=label, arm=arm, reply=reply)
            return child

        def finish(label, child):
            reply = child.request("quit")
            code = child.proc.wait(30)
            emit("exit", label=label, reply=reply, code=code)
            require(code == 0, "resident failed")

        with ExitStack() as stack:
            builder = resident(stack,"builder","A")
            request = json.dumps(dict(op="export",sessions=1,prefix=PREFIX)).encode()+b"\n"
            builder.proc.stdin.write(request)
            builder.proc.stdin.flush()
            reply = builder.receive(1800)
            emit("export",reply=reply)
            require(reply["file_sha256"] == probe.sha(canonical/f"1-{PREFIX}.bin") == snapshot_sha()
                    and reply["endpoint"] == endpoint and reply["prepare"]["prompt_sha256"] == prompt,
                    "canonical export differs")
            finish("builder",builder)
        with ExitStack() as stack:
            workers = {arm:resident(stack,arm,arm) for arm in "AB"}
            for arm, child in workers.items():
                reply = child.request("load",sessions=1,prefix=PREFIX,ids=signature["ids"])
                emit("load",arm=arm,reply=reply)
                require(reply == dict(file_sha256=snapshot_sha(), endpoint=endpoint), "wrong initial KV")
                for mode in ("isolated","post"):
                    reply = child.request(mode)
                    emit("warm",arm=arm,mode=mode,reply=reply)
                    require(reply["signature"] == signature, "warm parity")
            for pair, order in enumerate(ORDERS):
                modes = ("isolated","post") if pair%2 == 0 else ("post","isolated")
                for mode in modes:
                    for arm in order:
                        reply = workers[arm].request(mode)
                        emit("timed",pair=pair,arm=arm,mode=mode,reply=reply)
                        require(reply["signature"] == signature, "sample parity")
                print(f"fixed pair {pair+1}/{len(ORDERS)} complete", flush=True)
            for arm, child in workers.items():
                reply = child.request("verify")
                emit("verify",arm=arm,reply=reply)
                require(reply == endpoint, "parent KV changed")
                finish(arm,child)
        emit("complete")


def score(out):
    endpoint, signature, prompt = original.anchor(1, PREFIX)
    journal = out/"fixed.jsonl"
    rows = iter(map(json.loads,journal.read_bytes().splitlines()))
    last = 0
    memory = []

    def take(event, **fields):
        nonlocal last
        row = next(rows,None)
        require(row and row["event"] == event and all(row[k] == v for k,v in fields.items())
                and type(row["time_ns"]) is int and row["time_ns"] > last, f"unexpected {event} {fields}")
        memory.append(row["memory"])
        last = row["time_ns"]
        return row

    start = take("start", driver=probe.sha(Path(__file__)), fixture=fixture_sha(), orders=list(ORDERS),
                 manifests={arm:probe.sha(out/f"{arm}.json") for arm in "AB"}, model=prior.MODEL["files"])
    require((out/"A.json").read_bytes() == (OLD/"A.json").read_bytes(), "wrong baseline manifest")
    build_record = json.loads((out/"B.json").read_bytes())
    require(build_record["fixture_sha256"] == fixture_sha() and build_record["go"] == prior.VERSION
            and build_record["revision"] == CANDIDATE, "wrong candidate")
    pids = set()

    def ready(label, arm):
        reply = take("ready",label=label,arm=arm)["reply"]
        require(reply["ready"] and not reply["instrumented"] and reply["format"] == "f16" and
                reply["workers"] == 4 and reply["shape"] == [24,896,14,2,64] and
                type(reply["pid"]) is int and reply["pid"] > 0 and reply["pid"] not in pids, "not a fresh resident")
        pids.add(reply["pid"])

    def sample(event, mode, **fields):
        reply = take(event, mode=mode, **fields)["reply"]
        require(reply["signature"] == signature and len(reply["decode_ns"]) == 7 and
                all(type(v) is int and v > 0 for v in reply["decode_ns"]), "decode witness mismatch")
        if mode == "post":
            require(reply["tile_endpoint"] == endpoint and reply["gap_ns"] >= 0 and reply["tile_ns"] > 0,
                    "tile or decode input mismatch")
        return sum(reply["decode_ns"])

    ready("builder","A")
    export = take("export")["reply"]
    require(export["endpoint"] == endpoint and export["file_sha256"] == snapshot_sha() and
            export["prepare"]["prompt_sha256"] == prompt, "canonical export mismatch")
    take("exit",label="builder",reply={"stopped":True},code=0)
    for arm in "AB":
        ready(arm,arm)
    for arm in "AB":
        take("load",arm=arm,reply=dict(endpoint=endpoint,file_sha256=snapshot_sha()))
        for mode in ("isolated","post"):
            sample("warm",mode,arm=arm)
    timing = {"isolated":[], "post":[]}
    for pair, order in enumerate(ORDERS):
        modes = ("isolated","post") if pair%2 == 0 else ("post","isolated")
        for mode in modes:
            timing[mode].append([sample("timed",mode,pair=pair,arm=a) for a in order])
    for arm in "AB":
        take("verify",arm=arm,reply=endpoint)
        take("exit",label=arm,reply={"stopped":True},code=0)
    end = take("complete")
    require(next(rows,None) is None,"unexpected trailing events")
    memory.append(start["initial"])
    require(all(30 <= m["free_percent"] <= 100 and m["swapouts"] == start["initial"]["swapouts"]
                for m in memory), "memory guard")
    stats = {}
    for mode, times in timing.items():
        ratios = [Fraction(values[order.index("B")], values[order.index("A")])
                  for order,values in zip(ORDERS,times) if order in ("AB","BA")]
        controls = [str(Fraction(values[1],values[0]))
                    for order,values in zip(ORDERS,times) if order in ("AA","BB")]
        middle = median(ratios)
        wins = sum(v < 1 for v in ratios)
        stats[mode] = dict(ratios=[str(v) for v in ratios],median_ratio=str(middle),
                           measurements_ns=times, same_arm_ratios=controls, wins=wins,
                           passed=middle <= Fraction(98,100) and wins >= 6)
    return dict(passed=all(r["passed"] for r in stats.values()),exact=True,stats=stats,
                journal_sha256=probe.sha(journal),start_ns=start["time_ns"],end_ns=end["time_ns"],
                min_free_percent=min(m["free_percent"] for m in memory))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action",required=True)
    prep, live, offline = [actions.add_parser(c) for c in ("build","run","score")]
    prep.add_argument("revision")
    prep.add_argument("builds",type=Path)
    for name in ("snapshot","builds","out"):
        live.add_argument(name,type=Path)
    offline.add_argument("out",type=Path)
    args = parser.parse_args()
    if args.action == "build":
        build(args.revision,args.builds.resolve())
    elif args.action == "run":
        run(args.snapshot.resolve(),args.builds.resolve(),args.out.resolve())
    else:
        print(json.dumps(score(args.out.resolve()),indent=2))
