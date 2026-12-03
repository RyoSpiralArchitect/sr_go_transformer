#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare the released pair, prior four-output and FP16-widening Q8 head on real Llama inputs."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import platform
import re
from statistics import median
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "m4-q8-head-single-20261202"
sys.path.insert(0, str(PRIOR))
import capture as previous

probe, tiles, require = previous.probe, previous.tiles, previous.require
read, same = previous.read, previous.same
go_function, replace = previous.go_function, tiles.replace_once
MODES = "ACD"
CONTRASTS = ("AC", "AD", "CD")
TRANSLATE = str.maketrans("ABC", MODES)
OLD_DOT = b"dotQ8HeadSingleFourNEON"
NEW_DOT = b"dotQ8HeadSingleFourHalfNEON"


def schedule(run):
    return [(phase, op.translate(TRANSLATE)) for phase, op in previous.schedule(run)]


def instrument(files):
    a, c, d = (files[k] for k in MODES)
    asm, go = previous.ASM_FILE, previous.GO_FILE
    for path in a.keys() - {asm, go}:
        require(a[path] == c[path] == d[path], "unexpected runtime delta: " + path)
    require(c[asm].startswith(a[asm]) and d[asm].startswith(a[asm]), "changed released assembly")
    # Route A and C through their exact dispatch bodies and D through its ordinary
    # dispatcher, including the feature test. The counted copies run only for the witness.
    old_leaf = c[asm][len(a[asm]):]
    require(old_leaf.lstrip().startswith("TEXT ·".encode() + OLD_DOT + b"(SB)") and old_leaf.count(b"TEXT ") == 1,
            "unexpected archived leaf")
    require(OLD_DOT not in d[asm] and NEW_DOT in d[asm], "unexpected candidate leaf")
    d[asm] += b"\n" + old_leaf
    decl = re.findall(rb"(?m)^//go:noescape\nfunc " + OLD_DOT + rb"\([^\n]+", c[go])
    require(len(decl) == 1, "missing archived declaration")
    d[go] += b"\n" + decl[0] + b"\n"

    # The old capture fixture indexed A/B/C by ASCII offset. Sparse constant
    # indices keep this journal's A/C/D labels identical to the arm revisions.
    hook = (PRIOR / "capture.go.txt").read_bytes()
    hook = replace(hook, b"[3]headDispatcher{releasedHead, singlePairHead, linearQ8HeadNEON}",
                   b"[...]headDispatcher{'A': releasedHead, 'C': priorHead, 'D': linearQ8HeadNEON}")
    hook = replace(hook, b"[3]headDispatcher{countReleasedHead, countSinglePairHead, countSingleFourHead}",
                   b"[...]headDispatcher{'A': countA, 'C': countC, 'D': countD}")
    hook = replace(hook, b"countedHeads[arm-'A']", b"countedHeads[arm]")
    hook = replace(hook, b"timedHeads[order[slot]-'A']", b"timedHeads[order[slot]]")
    extra = [hook]
    for i, (arm, timed, dot) in enumerate(zip(MODES, (b"releasedHead", b"priorHead", b"linearQ8HeadNEON"),
                                               (b"a, b, c, d := dotQ8HeadNEON(", OLD_DOT + b"(", NEW_DOT + b"("))):
        body = go_function(files[arm][go], b"linearQ8HeadNEON")
        if arm != "D":
            helper = b"q8HeadOutputsPerDot" if arm == "A" else b"q8HeadLlamaTile"
            local = b"selectHead" + arm.encode()
            extra.append(replace(go_function(files[arm][go], helper), helper, local))
            body = replace(body, helper + b"(", local + b"(")
            extra.append(replace(body, b"func linearQ8HeadNEON(", b"func " + timed + b"("))
        counted = replace(body, b"func linearQ8HeadNEON(", b"func count" + arm.encode() + b"(")
        extra.append(replace(counted, dot, f"routeCounts[{i}].Add(1)\n".encode() + dot))
    d[previous.HOOK] = b"\n\n".join(extra) + b"\n"
    main = "cmd/monolith/monolith.go"
    d[main] = replace(d[main], previous.HEAD, previous.HEAD.replace(b"linearHeadInto", b"recordHead"))
    resident = "cmd/monolith/resident_test.go"
    commands = re.sub(rb'"(?:witness-[ABC]|[ABC]{2})"',
                      lambda m: m[0].decode().translate(TRANSLATE).encode(), previous.COMMANDS)
    d[resident] = replace(d[resident], b"var c *residentCase", b"var fixed *capturedHead\nvar c *residentCase")
    d[resident] = replace(d[resident], b'case "quit":', commands)
    return d


def build(fixture, dest, go):
    spec = read(HERE / "protocol.json")
    revisions = spec["revisions"]
    require(set(revisions) == set(MODES), "wrong screen arms")
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == tiles.SPEC["go"], "unexpected compiler")
    files = {arm: previous.down.sources(fixture, rev) for arm, rev in revisions.items()}
    archived = read(PRIOR / "builds.json")
    for arm in ("A", "C"):
        require(probe.digests(files[arm]) == archived[arm]["sources"], "changed historical sources for " + arm)
    dest.mkdir(parents=True, exist_ok=False)
    manifest = previous.down.compile_files(instrument(files), dest, go, env)
    manifest.update(revisions=revisions, protocol=probe.sha(HERE / "protocol.json"), go=tiles.SPEC["go"])
    (dest / "build.json").write_text(json.dumps(manifest, indent=2) + "\n")


def header():
    spec = read(HERE / "protocol.json")
    manifest = read(HERE / "screen-build.json")
    protocol = probe.sha(HERE / "protocol.json")
    require(manifest["protocol"] == protocol and manifest["revisions"] == spec["revisions"] and
            manifest["go"] == tiles.SPEC["go"], "screen build differs from protocol")
    start, _, _ = tiles.parent.golden("llama32-3b")
    return dict(cpu=tiles.SPEC["cpu"], feat_fp16=1, protocol=protocol, build=probe.sha(HERE / "screen-build.json"),
                revisions=spec["revisions"], binary=manifest["binary"], revision=start["revision"], files=start["files"],
                driver=probe.sha(HERE / "screen.py"), previous_driver=probe.sha(PRIOR / "capture.py"),
                previous_journal=probe.sha(PRIOR / "events.jsonl"), corpus=probe.sha(probe.CORPUS))


class Outputs(previous.Outputs):
    def __init__(self):
        super().__init__()
        archive = map(json.loads, (PRIOR / "events.jsonl").read_bytes().splitlines())
        captured = next(e["result"] for e in archive if e["phase"] == "capture")
        self.weights = {key: captured[key] for key in ("weight_sha256", "scale_sha256")}

    def check(self, phase, op, pid, value):
        if phase != "witness":
            return super().check(phase, op, pid, value)
        arm = op[-1]
        counts = [0, 0, 0]
        counts[MODES.index(arm)] = 7 * (64128 if arm == "A" else 32064)
        require(same(value, dict(arm=arm, pid=pid, counts=counts, outputs=self.outputs)),
                "leaf routing or witness outputs differ: " + arm)


def collect(snapshot, builds, dest):
    info, outputs = header(), Outputs()
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    feat = probe.command("/usr/sbin/sysctl", "-n", "hw.optional.arm.FEAT_FP16")
    require((platform.system(), platform.machine(), cpu, feat) == ("Darwin", "arm64", info["cpu"], "1"),
            "requires Apple M4 with FEAT_FP16")
    binary = builds / "resident.test"
    require(probe.sha(binary) == info["binary"] and probe.sha(builds / "build.json") == info["build"],
            "capture executable differs")
    dest.mkdir(parents=True, exist_ok=False)
    with (dest / "events.jsonl").open("x", buffering=1) as log, TemporaryDirectory(dir=dest) as temp:
        def emit(**row):
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=log)

        initial = probe.memory()
        emit(phase="start", header=info, memory=initial)

        def guard(m):
            if m["free_percent"] < tiles.SPEC["limits"]["min_free_percent"] or m["swapouts"] != initial["swapouts"]:
                emit(phase="memory_stop", memory=m)
                raise ValueError("host memory outside the protocol")
            return m

        guard(initial)
        tiles.parent.stage(snapshot, Path(temp), info["files"])
        env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=temp, MONOLITH_M4_GPT2="0",
                   MONOLITH_RESIDENT_CORPUS=str(probe.CORPUS))
        case = dict(sessions=1, prefix=128, kv="f16")
        for run in range(2):
            with (dest / f"process-{run}.log").open("xb") as stderr:
                before_load = guard(probe.memory())
                child = probe.Worker(binary, env, stderr)
                try:
                    for phase, op in schedule(run):
                        before = before_load if phase == "ready" else guard(probe.memory())
                        begin = time.monotonic_ns()
                        result = child.receive(300) if phase == "ready" else child.ask(
                            op, case if phase == "prepare" else None, seconds=300)
                        end = time.monotonic_ns()
                        after = probe.memory()
                        emit(phase=phase, op=op, run=run, pid=child.proc.pid, before=before, after=after,
                             begin=begin, end=end, result=result)
                        outputs.check(phase, op, child.proc.pid, result)
                        guard(after)
                    code = child.proc.wait(10)
                    emit(phase="exit", run=run, pid=child.proc.pid, code=code)
                    require(code == 0, "unclean capture exit")
                finally:
                    child.stop()
            print("Completed capture process", run + 1, flush=True)


def score(path):
    data = path.read_bytes()
    rows = iter(map(json.loads, data.splitlines()))

    def take(**fields):
        row = next(rows, None)
        require(isinstance(row, dict) and all(k in row and same(row[k], v) for k, v in fields.items()),
                "missing or out-of-order event")
        return row

    first = take(phase="start", header=header())
    swaps = first["memory"]["swapouts"]
    free = []

    def memory(m):
        require(previous.positive_int(m["swapouts"], 0) and m["swapouts"] == swaps and
                previous.positive_int(m["free_percent"], tiles.SPEC["limits"]["min_free_percent"]) and
                m["free_percent"] <= 100, "invalid memory sample")
        free.append(m["free_percent"])

    memory(first["memory"])
    outputs, end, pids = Outputs(), 0, set()
    mixed = {k: [] for k in CONTRASTS}
    controls = {k: [] for k in MODES}
    for run in range(2):
        sequence = 0
        for phase, op in schedule(run):
            r = take(phase=phase, op=op, run=run)
            if phase == "ready":
                pid = r["pid"]
                require(previous.positive_int(pid) and pid not in pids, "reused process")
                pids.add(pid)
            require(same(r["pid"], pid) and previous.positive_int(r["begin"], end + 1) and
                    previous.positive_int(r["end"], r["begin"] + 1), "invalid process or interval")
            end = r["end"]
            memory(r["before"])
            memory(r["after"])
            v = r["result"]
            outputs.check(phase, op, pid, v)
            if phase not in ("prime", "pair"):
                continue
            sequence += 1
            require(same(v["sequence"], sequence), "wrong sequence")
            for key in ("ns", "allocations", "bytes", "gc"):
                vals = v[key]
                require(isinstance(vals, list) and len(vals) == 2 and all(
                    previous.positive_int(n, int(key == "ns")) for n in vals), "invalid sweep " + key)
            require(sum(v["ns"]) <= end - r["begin"], "sweep exceeds interval")
            if phase == "pair":
                if op[0] == op[1]:
                    controls[op[0]].append(Fraction(v["ns"][1], v["ns"][0]))
                else:
                    mixed["".join(sorted(op))].append((run, v))
        take(phase="exit", run=run, pid=pid, code=0)
    sentinel = object()
    require(next(rows, sentinel) is sentinel, "trailing events")
    noise = median(abs(r - 1) for rs in controls.values() for r in rs)
    comparisons = {}
    for modes, samples in mixed.items():
        # Use #102's reporting format. Compare integer timing ratios exactly at
        # the 0.5% and same-mode cutoffs, including process/order medians.
        comp = previous.comparison(samples, modes, float(noise))
        ratios = []
        for run, v in samples:
            ns = dict(zip(v["order"], v["ns"]))
            ratios.append((run, v["order"][0], Fraction(ns[modes[1]], ns[modes[0]])))
        values = [r for _, _, r in ratios]
        mid = median(values)
        comp["checks"].update(median=mid <= Fraction(199, 200), wins=sum(r < 1 for r in values) >= 9,
            both_processes=all(median(r for i, _, r in ratios if i == n) < 1 for n in (0, 1)),
            both_orders=all(median(r for _, a, r in ratios if a == arm) < 1 for arm in modes),
            exceeds_same_kernel_variation=1-mid > noise)
        comp["passed"] = all(comp["checks"].values())
        comparisons[modes] = comp
    projections = 2 * len(outputs.inputs) * (sum(map(len, mixed.values())) + sum(map(len, controls.values())))
    passed = all(comparisons[k]["passed"] for k in ("AD", "CD"))
    return dict(journal_sha256=probe.sha(path), comparisons=comparisons, selected="D" if passed else "A", passed=passed,
                same_mode={k: previous.summary(list(map(float, rs))) for k, rs in controls.items()},
                same_mode_median_absolute_change=float(noise), evaluated_projections=projections,
                min_free_percent=min(free), new_swapouts=0)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    b = commands.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    r = commands.add_parser("run")
    for name in ("snapshot", "builds", "out"):
        r.add_argument(name, type=Path)
    s = commands.add_parser("score")
    s.add_argument("journal", type=Path)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
    else:
        print(json.dumps(score(args.journal), indent=2, allow_nan=False))
