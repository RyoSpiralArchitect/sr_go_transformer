#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build and collect fixed Qwen decode and attention replays on Apple M4."""
import argparse
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "m4-q8-head-20261201"))
from measure import probe, stage

SPEC = json.loads((HERE / "protocol.json").read_bytes())
MODEL = json.loads((HERE.parent / "m4-sampling-cutoff-20261203/http-protocol.json").read_bytes())
PHASES = ("stage-A", "stage-B", "ordinary")
ORDERS = ("AB", "BA", "AA", "BA", "AB", "BB")
VERSION = "go version go1.27.1 darwin/arm64"
CANDIDATE = "fc2bab3b4c8128f48b908f87b7bc43464afd6820"
CORPUS = ROOT / "validation/quality/corpus.json"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def save(path, obj):
    with path.open("x") as out:
        print(json.dumps(obj, indent=2), file=out)


def inputs():
    paths = [Path(__file__), HERE / "protocol.json", HERE / "resident_test.go.txt",
             HERE / "instrument.py", HERE / "stage_test.go.txt", CORPUS,
             HERE.parent / "m4-sampling-cutoff-20261203/http-protocol.json",
             Path(sys.modules["measure"].__file__), Path(probe.__file__),
             Path(sys.modules[probe.Worker.__module__].__file__),
             ROOT / "scripts/compare_inference.py", ROOT / "scripts/quant_quality.py"]
    return {str(p.relative_to(ROOT)): probe.sha(p) for p in paths}


def all_digests(folder):
    return {str(p.relative_to(folder)): probe.sha(p) for p in sorted(folder.rglob("*")) if p.is_file()}


def build(ref, root, arm, go):
    expected = SPEC["base"] if arm == "A" else CANDIDATE
    require(ref == expected, "unexpected runtime revision")
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == VERSION, "use the pinned Go toolchain")
    root.mkdir(parents=True, exist_ok=True)
    dest = root / arm
    dest.mkdir()
    archive = subprocess.check_output(["git", "archive", ref, "--", "cmd/monolith", "go.mod", "go.sum"], cwd=ROOT)
    result = dict(revision=ref, go=VERSION, binaries={}, compiled={})
    for mode in ("ordinary", "stage"):
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            src = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                for member in tar:
                    if member.isfile():
                        path = src / member.name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(tar.extractfile(member).read())
            package = src / "cmd/monolith"
            if mode == "ordinary":
                result["production"] = {k: v for k, v in all_digests(src).items()
                                        if k in ("go.mod", "go.sum") or
                                        (k.endswith((".go", ".s")) and not k.endswith("_test.go"))}
            shutil.copyfile(HERE / "resident_test.go.txt", package / "kv7_resident_test.go")
            if mode == "stage":
                subprocess.run([sys.executable, "-B", "-S", HERE / "instrument.py", package], check=True)
            # A stable digest covers all compiled fixture and runtime source files.
            hashes = all_digests(src)
            result["compiled"][mode] = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
            binary = dest / mode
            subprocess.run([go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
                           cwd=src, env=env, check=True)
            result["binaries"][mode] = probe.sha(binary)
    save(root / (arm + ".json"), result)


def manifest(builds, arms):
    data = {a: json.loads((builds / (a + ".json")).read_bytes()) for a in arms}
    for a, d in data.items():
        require(d["revision"] == (SPEC["base"] if a == "A" else CANDIDATE) and d["go"] == VERSION and
                set(d["binaries"]) == {"stage", "ordinary"} and
                all(re.fullmatch("[0-9a-f]{64}", h) for h in d["binaries"].values()) and
                d["binaries"]["stage"] != d["binaries"]["ordinary"], "invalid build identities")
    return data


def arms_for(phase):
    return "AB" if phase == "ordinary" else phase[-1]


class Resident(probe.Worker):
    def __init__(self, binary, env, diagnostic):
        self.proc = subprocess.Popen([binary, "-test.run=^TestHFResidentHeadPerf$", "-test.timeout=0"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostic, env=env)
        self.diagnostic = diagnostic
        self.buffer = b""

    def request(self, op, **fields):
        self.proc.stdin.write(json.dumps(dict(op=op, **fields)).encode() + b"\n")
        self.proc.stdin.flush()
        return self.receive(1800 if op == "prepare" else 240)


def schedule(phase):
    arms = arms_for(phase)
    for sessions in SPEC["sessions"]:
        for prefix in SPEC["prefixes"]:
            for arm in arms:
                yield "prepare", arm, {"sessions": sessions, "prefix": prefix}
            if phase == "ordinary":
                for arm in arms:
                    yield "warm", arm, {"sessions": sessions, "prefix": prefix}
                for pair, order in enumerate(ORDERS, 1):
                    for slot, arm in enumerate(order):
                        yield "timed", arm, {"sessions": sessions, "prefix": prefix, "pair": pair, "slot": slot}
            else:
                yield "attention", arms, {"sessions": sessions, "prefix": prefix}


def header(phase, builds):
    arms = arms_for(phase)
    require(SPEC["model"] == MODEL["repo"] and SPEC["snapshot"] == MODEL["revision"], "model identity mismatch")
    return dict(phase=phase, cpu=SPEC["cpu"], files=MODEL["files"], inputs=inputs(),
                manifests={a: probe.sha(builds / (a + ".json")) for a in arms})


def collect(snapshot, builds, out, phase):
    require((platform.system(), platform.machine(), probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"))
            == ("Darwin", "arm64", SPEC["cpu"]), "requires Apple M4")
    arms = arms_for(phase)
    mode = "ordinary" if phase == "ordinary" else "stage"
    identities = manifest(builds, arms)
    out.mkdir(parents=True, exist_ok=True)
    with (out / (phase + ".jsonl")).open("x", buffering=1) as journal, ExitStack() as cleanup:
        def emit(event, **fields):
            print(json.dumps(dict(event=event, time_ns=time.monotonic_ns(), **fields), separators=(",", ":")), file=journal)
        emit("start", **header(phase, builds), memory=probe.memory())
        assets = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=out)))
        stage(snapshot, assets, MODEL["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=str(assets), MONOLITH_RESIDENT_CORPUS=str(CORPUS))
        workers = {}
        for arm in arms:
            binary = builds / arm / mode
            require(probe.sha(binary) == identities[arm]["binaries"][mode], "executable hash mismatch")
            log = cleanup.enter_context((out / f"{phase}-{arm}.log").open("xb"))
            worker = Resident(binary, env, log)
            cleanup.callback(worker.stop)
            workers[arm] = worker
            reply = worker.receive(240)
            require(reply["pid"] == worker.proc.pid, "unexpected resident pid")
            emit("ready", arm=arm, reply=reply, memory=probe.memory())
        for event, arm, fields in schedule(phase):
            op = "decode" if event in ("warm", "timed") else event
            args = fields if op == "prepare" else {}
            reply = workers[arm].request(op, **args)
            emit(event, arm=arm, **fields, reply=reply, memory=probe.memory())
            if event in ("prepare", "attention"):
                print(phase, event, arm, fields, flush=True)
        for arm, worker in workers.items():
            reply = worker.request("quit")
            code = worker.proc.wait(30)
            emit("exit", arm=arm, reply=reply, code=code, memory=probe.memory())
            require(code == 0 and reply.get("stopped") is True, "resident failed to stop")
        emit("complete", memory=probe.memory())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("rev")
    b.add_argument("builds", type=Path)
    b.add_argument("--arm", choices=["A", "B"], required=True)
    b.add_argument("--go", default="go")
    r = sub.add_parser("run")
    for name in ("snapshot", "builds", "out"):
        r.add_argument(name, type=Path)
    r.add_argument("--phase", choices=PHASES, required=True)
    s = sub.add_parser("score")
    s.add_argument("archive", type=Path)
    s.add_argument("--builds", type=Path)
    args = cli.parse_args()
    if args.cmd == "build":
        build(args.rev, args.builds.resolve(), args.arm, args.go)
    elif args.cmd == "run":
        collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve(), args.phase)
    else:
        sys.path.insert(0, str(HERE))
        import replay as scoring
        print(json.dumps(scoring.score(args.archive, args.builds or args.archive), indent=2, allow_nan=False))
