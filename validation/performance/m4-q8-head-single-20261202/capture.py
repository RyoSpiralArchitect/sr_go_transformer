#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare three native Q8 head paths on captured single-session decoder inputs."""
import argparse
import json
from pathlib import Path
import platform
import re
from statistics import median
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-down-four-outputs-20261202"))
import measure_tiles as tiles
from assess_tiles import positive_int, require, summary

down, probe, same = tiles.down, tiles.probe, tiles.same
GO_FILE = "cmd/monolith/q8_head_darwin_arm64.go"
HOOK = "cmd/monolith/captured_head_test.go"
HEAD = b"linearHeadInto(executor, w.Logits[:heads*c.Vocab], w.N[:heads*d], head, heads)"


def read(path):
    return json.loads(path.read_bytes())


ASM_FILE = GO_FILE.removesuffix(".go") + ".s"
PRIOR = HERE.parent / "m4-q8-head-four-20261202"
MODES = "ABC"
CONTRASTS = ("AB", "AC", "BC")
# Six mixed pairs per contrast and two controls per arm, per process.
# The second process reverses time and slot order.
FIRST = "AB CA AA BC CB BB AC BA CC BC AB CA AC BA CC CB CA BB BC AB AA BA CB AC".split()
ORDERS = (FIRST, [pair[::-1] for pair in reversed(FIRST)])
COMMANDS = b'''case "capture-real":
            if fixed != nil {t.Fatal("duplicate capture")}
            var info map[string]any
            fixed, info = captureRealHead(t, ctx, c)
            reply(info)
        case "witness-A", "witness-B", "witness-C":
            if fixed == nil {t.Fatal("capture before witness")}
            reply(fixed.witness(req.Op[len(req.Op)-1]))
        case "AA","AB","AC","BA","BB","BC","CA","CB","CC":
            if fixed == nil {t.Fatal("capture before replay")}
            reply(fixed.pair(req.Op))
        case "seal-real":
            reply(fixed.identities())
        case "quit":'''


def schedule(run):
    yield "ready", "ready"
    yield "prepare", "prepare"
    yield "capture", "capture-real"
    for arm in (MODES if run == 0 else MODES[::-1]):
        yield "witness", "witness-" + arm
    for order in (("AB", "CA", "BC") if run == 0 else ("CB", "AC", "BA")):
        yield "prime", order
    for pair in ORDERS[run]:
        yield "pair", pair
    yield "seal", "seal-real"
    yield "quit", "quit"


def go_function(source, name):
    matches = re.findall(rb"(?ms)^func " + name + rb"\(.*?^}", source)
    require(len(matches) == 1, "missing or ambiguous native function " + name.decode())
    return matches[0]


def instrument(files):
    # C supplies the normal binary's assembly, including the unchanged released
    # pair and two-row four-output kernels. Append the B-only kernel from B.
    a, b, c = (files[arm] for arm in MODES)
    untouched = {name for name in a if name not in {GO_FILE, ASM_FILE}}
    require(all(a[n] == b[n] == c[n] for n in untouched), "unexpected runtime delta")
    require(b[ASM_FILE].startswith(a[ASM_FILE]) and c[ASM_FILE].startswith(a[ASM_FILE]),
            "released assembly changed")
    single_pair = b"dotQ8HeadSinglePairNEON"
    start = b"TEXT \xc2\xb7" + single_pair + b"(SB)"
    extra = b[ASM_FILE][len(a[ASM_FILE]):]
    require(extra.lstrip().startswith(start) and extra.count(b"TEXT ") == 1 and single_pair not in c[ASM_FILE],
            "unexpected B-only assembly")
    c[ASM_FILE] += b"\n" + extra
    declaration = re.findall(rb"(?m)^//go:noescape\nfunc " + single_pair + rb"\([^\n]+", b[GO_FILE])
    require(len(declaration) == 1, "expected B-only declaration")
    c[GO_FILE] += b"\n" + declaration[0] + b"\n"
    helper = go_function(a[GO_FILE], b"q8HeadOutputsPerDot")
    helper = tiles.replace_once(helper, b"q8HeadOutputsPerDot", b"releasedHeadTile")
    require(go_function(b[GO_FILE], b"q8HeadLlamaTile") == go_function(c[GO_FILE], b"q8HeadLlamaTile"),
            "candidate selectors differ")
    timed = []
    counted = []
    names = (b"releasedHead", b"singlePairHead", b"linearQ8HeadNEON")
    witnesses = (b"countReleasedHead", b"countSinglePairHead", b"countSingleFourHead")
    dots = (b"a, b, c, d := dotQ8HeadNEON(", single_pair + b"(", b"dotQ8HeadSingleFourNEON(")
    for i, arm in enumerate(MODES):
        body = go_function(files[arm][GO_FILE], b"linearQ8HeadNEON")
        if arm == "A":
            body = tiles.replace_once(body, b"q8HeadOutputsPerDot(", b"releasedHeadTile(")
        if arm != "C":
            timed.append(tiles.replace_once(body, b"func linearQ8HeadNEON(", b"func " + names[i] + b"("))
        observed = tiles.replace_once(body, b"func linearQ8HeadNEON(", b"func " + witnesses[i] + b"(")
        counted.append(tiles.replace_once(observed, dots[i],
                       f"routeCounts[{i}].Add(1)\n".encode() + dots[i]))
    runtime = "cmd/monolith/monolith.go"
    c[runtime] = tiles.replace_once(c[runtime], HEAD, HEAD.replace(b"linearHeadInto", b"recordHead"))
    resident = "cmd/monolith/resident_test.go"
    c[resident] = tiles.replace_once(c[resident], b"var c *residentCase", b"var fixed *capturedHead\nvar c *residentCase")
    c[resident] = tiles.replace_once(c[resident], b'case "quit":', COMMANDS)
    c[HOOK] = b"\n\n".join([(HERE / "capture.go.txt").read_bytes(), helper, *timed, *counted]) + b"\n"
    return c


def build(fixture, dest, go):
    spec = read(HERE / "protocol.json")
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == tiles.SPEC["go"], "wrong compiler")
    require(set(spec["revisions"]) == set(MODES), "wrong revisions")
    files = {arm: down.sources(fixture, ref) for arm, ref in spec["revisions"].items()}
    dest.mkdir(parents=True, exist_ok=False)
    manifest = down.compile_files(instrument(files), dest, go, env)
    manifest.update(revisions=spec["revisions"], protocol=probe.sha(HERE / "protocol.json"), go=tiles.SPEC["go"])
    (dest / "build.json").write_text(json.dumps(manifest, indent=2) + "\n")


def header():
    spec, pins, manifest = [read(HERE / name) for name in ("protocol.json", "pins.json", "build.json")]
    for key in ("protocol", "build", "reference"):
        require(pins[key] == probe.sha(HERE / (key + ".json")), "wrong pinned " + key)
    require(manifest["revisions"] == spec["revisions"] and manifest["protocol"] == pins["protocol"] and
            manifest["go"] == tiles.SPEC["go"] and spec["parent_routing"] == probe.sha(PRIOR / "routing.json"),
            "wrong capture identities")
    start, _, _ = tiles.parent.golden("llama32-3b")
    return dict(cpu=tiles.SPEC["cpu"], system=["Darwin", "arm64"], revisions=spec["revisions"],
                protocol=pins["protocol"], build=pins["build"], reference=pins["reference"],
                prior_reference=spec["parent_routing"], binary=manifest["binary"], driver=probe.sha(Path(__file__)),
                revision=start["revision"], files=start["files"], corpus=probe.sha(probe.CORPUS))


class Outputs:
    def __init__(self):
        _, self.ready, warms = tiles.parent.golden("llama32-3b")
        self.warm = warms[1]
        calls = read(HERE / "reference.json")["cases"]["1"]["calls"]
        prior = read(PRIOR / "routing.json")["cases"]["1"]["calls"]
        require(len(calls) == len(prior) == 7 and self.ready["executor_bytes"] == 120, "wrong capture geometry")
        for key in ("input_sha256", "output_sha256"):
            require([c[key] for c in calls] == [c[key] for c in prior], "fresh capture differs from #101")
        self.inputs = [c["input_sha256"] for c in calls]
        self.outputs = [c["output_sha256"] for c in calls]
        require(all(re.fullmatch("[0-9a-f]{64}", h) for h in self.inputs + self.outputs)
                and len(set(self.inputs)) == len(set(self.outputs)) == 7, "invalid reference hashes")
        self.weights = None


    def check(self, phase, op, pid, v):
        if phase == "ready":
            expected = self.ready
        elif phase == "prepare":
            expected = self.warm
        elif phase in ("capture", "seal"):
            weights = {key: v[key] for key in ("weight_sha256", "scale_sha256")}
            require(all(isinstance(val, str) and re.fullmatch("[0-9a-f]{64}", val) for val in weights.values()),
                    "invalid Q8 weight digest")
            if self.weights is None:
                self.weights = weights
            expected = dict(pid=pid, inputs=self.inputs, outputs=self.outputs, boundaries=7, **self.weights)
            if phase == "capture":
                expected["signature"] = self.warm["decode"]
        elif phase == "witness":
            arm = op[-1]
            counts = [0, 0, 0]
            counts[MODES.index(arm)] = 7 * (32064 if arm == "C" else 64128)
            expected = dict(pid=pid, arm=arm, counts=counts, outputs=self.outputs)
        elif phase in ("prime", "pair"):
            expected = dict(pid=pid, order=op, outputs=[self.outputs, self.outputs])
            v = {key: v.get(key) for key in expected}
        else:
            expected = {"stopped": True}
        require(same(v, expected), "wrong operands, routing or outputs at " + op)


def collect(snapshot, builds, dest):
    info, outputs = header(), Outputs()
    require([platform.system(), platform.machine()] == info["system"] and
            probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == info["cpu"], "requires Apple M4")
    binary = builds / "resident.test"
    require(probe.sha(binary) == info["binary"] and probe.sha(builds / "build.json") == info["build"],
            "different capture build")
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
        for run in range(len(ORDERS)):
            with (dest / f"process-{run}.log").open("xb") as stderr:
                before_load = guard(probe.memory())
                child = probe.Worker(binary, env, stderr)
                try:
                    for phase, op in schedule(run):
                        before = before_load if phase == "ready" else guard(probe.memory())
                        begin = time.monotonic_ns()
                        if phase == "ready":
                            result = child.receive(300)
                        else:
                            result = child.ask(op, case if phase == "prepare" else None, seconds=300)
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
            print("Completed head capture process", run + 1, flush=True)


def comparison(records, modes, noise):
    base, alt = modes
    groups = {arm: {k: [] for k in ("ns", "allocations", "bytes", "gc")} for arm in modes}
    runs, orders = [[], []], {arm: [] for arm in modes}
    for run, result in records:
        first, second = result["order"]
        ns = dict(zip(result["order"], result["ns"]))
        ratio = ns[alt] / ns[base]
        runs[run].append(ratio)
        orders[first].append(ratio)
        for i, arm in enumerate((first, second)):
            for key in groups[arm]:
                groups[arm][key].append(result[key][i])
    combined = summary(runs[0] + runs[1])
    require(len(runs[0]) == len(runs[1]) == len(orders[base]) == len(orders[alt]) == 6,
            "unbalanced comparison")
    counters = {arm: {k: median(v) for k, v in values.items()} for arm, values in groups.items()}
    checks = dict(median=combined["median"] <= 0.995, wins=combined["faster"] >= 9,
                  both_processes=all(median(r) < 1 for r in runs),
                  both_orders=all(median(r) < 1 for r in orders.values()),
                  exceeds_same_kernel_variation=1 - combined["median"] > noise)
    if base == "A":
        for key in ("allocations", "bytes"):
            checks[key] = counters[alt][key] <= counters[base][key]
    return dict(target=combined, by_process=list(map(summary, runs)),
                by_first={arm: summary(seq) for arm, seq in orders.items()}, medians=counters,
                passed=all(checks.values()), checks=checks)


def choose(comparisons):
    ab, ac, bc = (comparisons[name]["passed"] for name in CONTRASTS)
    if ac and (bc or not ab):
        return "C"
    return "B" if ab else "A"


def score_screen(path):
    expected, outputs = header(), Outputs()
    events = iter(map(json.loads, path.read_bytes().splitlines()))

    def take(**fields):
        row = next(events, None)
        require(isinstance(row, dict) and all(k in row and same(row[k], v) for k, v in fields.items()),
                "missing or out-of-order event")
        return row

    start = take(phase="start", header=expected)
    swapouts = start["memory"]["swapouts"]
    free, pids, end = [], set(), 0
    limits = tiles.SPEC["limits"]

    def memory(m):
        require(positive_int(m["swapouts"], 0) and m["swapouts"] == swapouts
                and positive_int(m["free_percent"], limits["min_free_percent"]) and m["free_percent"] <= 100,
                "invalid memory observation")
        free.append(m["free_percent"])

    memory(start["memory"])
    contrasts = {key: [] for key in CONTRASTS}
    controls = {arm: [] for arm in MODES}
    for run in range(len(ORDERS)):
        sequence = 0
        for phase, op in schedule(run):
            row = take(phase=phase, op=op, run=run)
            if phase == "ready":
                pid = row["pid"]
                require(positive_int(pid) and pid not in pids, "expected a fresh process")
                pids.add(pid)
            require(same(row["pid"], pid) and positive_int(row["begin"], end + 1) and
                    positive_int(row["end"], row["begin"] + 1), "invalid process or interval")
            end = row["end"]
            memory(row["before"])
            memory(row["after"])
            result = row["result"]
            outputs.check(phase, op, pid, result)
            if phase not in ("prime", "pair"):
                continue
            sequence += 1
            require(same(result["sequence"], sequence), "wrong sweep sequence")
            for key in ("ns", "allocations", "bytes", "gc"):
                v = result[key]
                require(isinstance(v, list) and len(v) == 2 and
                        all(positive_int(x, 1 if key == "ns" else 0) for x in v), "invalid native sweep " + key)
            ns = result["ns"]
            require(sum(ns) <= end - row["begin"], "sweep durations exceed wall time")
            if phase == "prime":
                continue
            first, second = result["order"]
            if first == second:
                controls[first].append(ns[1] / ns[0])
            else:
                contrasts["".join(sorted(result["order"]))].append((run, result))
        take(phase="exit", run=run, pid=pid, code=0)
    sentinel = object()
    require(next(events, sentinel) is sentinel, "trailing capture events")
    require(all(len(v) == 4 for v in controls.values()), "wrong same-mode controls")
    noise = median(abs(r - 1) for values in controls.values() for r in values)
    comparisons = {k: comparison(v, k, noise) for k, v in contrasts.items()}
    selected = choose(comparisons)
    return dict(journal_sha256=probe.sha(path), comparisons=comparisons, selected=selected, passed=selected != "A",
                same_mode={arm: summary(seq) for arm, seq in controls.items()}, same_mode_median_absolute_change=noise,
                evaluated_projections=sum(map(len, ORDERS))*2*7, min_free_percent=min(free), new_swapouts=0)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    b = subs.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    r = subs.add_parser("run")
    for name in ("snapshot", "builds", "out"):
        r.add_argument(name, type=Path)
    s = subs.add_parser("score")
    s.add_argument("journal", type=Path)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "run":
        collect(args.snapshot.resolve(), args.builds.resolve(), args.out.resolve())
    else:
        print(json.dumps(score_screen(args.journal), indent=2, allow_nan=False))
