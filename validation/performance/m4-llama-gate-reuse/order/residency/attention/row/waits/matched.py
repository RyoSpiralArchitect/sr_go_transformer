# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Interleave full stream launches without changing the resident process."""

from itertools import groupby, permutations
from collections import Counter
import gzip
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import observe, stream, stage, reference as ref, headroom, report
from order.panel import load, probe, require, worker

VARIABLE = "var launchPolicy atomic.Uint32\n\n"
HOOK = """\t\t// Test driver updates the policy only after the previous requests release.
\t\tpolicy := launchPolicy.Load()
\t\texecutor.groupOption = policy == 'Q' || policy == 'P' || policy == 'S'
\t\texecutor.gateOption = policy == 'P' || policy == 'S'
\t\texecutor.activateOption = policy == 'S'
"""
POST = """if len(req.Arm)!=1 || !strings.Contains("ZQPS",req.Arm) {t.Fatal("arm")}
            launchPolicy.Store(uint32(req.Arm[0]))
            """


def plan():
    return probe.sha(HERE / "matched.md")


def instrument(src):
    d = stream.instrument(src, "Y")
    main = src / stage.specialize.MAIN
    code = main.read_text()
    expected = load(HERE / "Y", "Y.json")["diagnostic"]["runtime"]
    require(probe.sha(main) == expected, "different Y decoder")
    # Place the test variable at an existing top-level blank line. The
    # Engine.run declaration itself follows another function directly.
    actor = "type kernelExecutor struct {"
    actor = code[code.rindex("\n\n", 0, code.index(actor)) + 2 : code.index(actor)] + actor
    compute = "\t\te.stats.Computing.Store(int64(n))"
    original = code
    code = stage.rep(code, actor, VARIABLE + actor)
    code = stage.rep(code, compute, HOOK + compute)
    main.write_text(stage.export.formatted(code))
    require(
        stage.rep(stage.rep(main.read_text(), HOOK, ""), VARIABLE, "") == original,
        "decoder changed",
    )
    path = main.parent / "fixed_stream_test.go"
    test = stage.rep(path.read_text(), "Op, Prompt string", "Op, Prompt, Arm string")
    call = "reply(observeLive(t, e, prompts, req.Order, s))"
    path.write_text(stage.export.formatted(stage.rep(test, call, POST + call)))
    d.update(runtime=probe.sha(main), decoder=expected, launch=plan(), driver=probe.sha(path))
    return d


def manifest(folder):
    info, base = load(folder, "L.json"), load(HERE / "Y", "Y.json")
    d = info["diagnostic"]
    require(
        all(info[k] == base[k] for k in ("go", "revision", "sources", "fixture_sha256"))
        and all(d[k] == v for k, v in base["diagnostic"].items() if k != "runtime")
        and d["runtime"] != d["decoder"] == base["diagnostic"]["runtime"]
        and d["launch"] == plan()
        and d["stream"] == stream.plan()
        and info["fixture_files"]["fixed_stream_test.go"] == d["driver"],
        "wrong launch fixture",
    )
    return info


def schedule():
    for batch, cell in observe.cells("Y"):
        if batch and cell != "short":
            for kind, group, arm in observe.schedule("Y", batch, cell):
                switch = (batch + group) % 2
                order = (("AB", "BA") if cell == "dual" else ("A", "B"))[switch]
                yield dict(batch=batch, cell=cell, kind=kind, group=group, arm=arm, order=order)


def run(folder, model):
    info = manifest(folder)
    require(
        probe.sha(folder / "L") == info["binary_sha256"] and probe.command("go", "version") == info["go"],
        "wrong actor",
    )
    initial = ref.preflight(folder, model, ())
    require(initial == headroom.check(folder, 6), "actor preflight")
    prior = load(HERE / "live", "result.json")
    recorder = ref.Recorder(folder / "journal.jsonl", initial)
    with recorder.log:
        recorder.hold(recorder.save("before", initial=initial, protocol=plan()), 30)
        recorder.save("load", binary=info["binary_sha256"])
        print("loading L", flush=True)
        with worker(folder, model, "L", "live") as child:
            recorder.hold(recorder.save("loaded"), 10)
            endpoint = child.request("prepare", prompt=stream.prompt())
            recorder.save("primed", endpoint=endpoint)
            require(endpoint == dict(ids=prior["prompts"], prefix=112 << 20), "different input tokens")
            for i, meta in enumerate(schedule(), 1):
                order = meta["order"]
                s = child.request("stream", order=["AB".index(p) for p in order], arm=meta["arm"])
                recorder.save("pulse", **meta, result=s)
                stream.verify(order, s, prior["signatures"])
                if i % 20 == 0:
                    print("verified", i, flush=True)
        recorder.save("after")


def quantities(s):
    times = [r["Received"] for r in s["streams"]]
    gaps = [b - a for v in times for a, b in zip(v, v[1:])]
    require(min(gaps) > 0, "non-positive interval")
    return dict(
        release=s["ns"],
        first=max(row[0] for row in times),
        gap=median(gaps),
        maximum=max(gaps),
        cpu=sum(s["cpu_io"][:2]),
    )


def comparison(groups, key):
    a, b = key
    result = {}
    for name in groups[0][1][a]:
        ratios = [
            (batch, list(g).index(a) < list(g).index(b), g[a][name] / g[b][name]) for batch, g in groups
        ]
        require(sum(early for _, early, _ in ratios) * 2 == len(groups), "unbalanced order")
        values = [x for _, _, x in ratios]
        result[name] = dict(
            ratio=median(values),
            wins=sum(x < 1 for x in values),
            passes=[median(x for batch, _, x in ratios if batch == i) for i in (1, 2)],
            orders=[median(x for _, early, x in ratios if early == first) for first in (True, False)],
        )
    return result


def analyze(rows, cell):
    runs = [r for r in rows if r["cell"] == cell]
    groups, controls = [], []
    arms = stage.LADDER
    for (batch, kind, index), bucket in groupby(runs, key=lambda r: (r["batch"], r["kind"], r["group"])):
        group = list(bucket)
        if kind == "control":
            first, second = group
            require(first["arm"] == second["arm"], "bad repeat")
            controls.append(
                dict(batch=batch, arm=first["arm"], ratio=second["result"]["ns"] / first["result"]["ns"])
            )
        elif kind == "mixed":
            require(
                Counter(r["arm"] for r in group) == Counter(arms) and len({r["order"] for r in group}) == 1,
                "mixed launch order",
            )
            groups.append((batch, {r["arm"]: quantities(r["result"]) for r in group}))
    if cell == "dual":
        require(
            sorted(tuple(g) for _, g in groups) == sorted(permutations(arms))
            and Counter(c["arm"] for c in controls) == dict.fromkeys(arms, 2),
            "dual coverage",
        )
    else:
        require(len(groups) == 8 and not controls, "single coverage")
    return dict(
        arms={
            a: stream.summary([r["result"] for r in runs if r["arm"] == a and r["kind"] == "mixed"])
            for a in arms
        },
        comparisons={k: comparison(groups, k) for k in ("SZ", "PZ", "QZ", "SP", "PQ")},
        controls=controls,
    )


def score(folder):
    info = manifest(folder)
    prior = load(HERE / "live", "result.json")
    raw = folder / "journal.jsonl"
    with raw.open() if raw.is_file() else gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        records = list(map(json.loads, f))
    reader = report.parent.GuardedJournal(records)
    require(reader.initial == headroom.check(folder, 6) and records[0]["protocol"] == plan(), "bad start")
    reader.hold(30)
    reader.take("load", binary=info["binary_sha256"])
    reader.take("loaded")
    reader.hold(10)
    reader.take("primed", endpoint=dict(ids=prior["prompts"], prefix=112 << 20))
    rows = []
    faults = []
    dual = False
    for i, meta in enumerate(schedule(), 1):
        pulse = reader.take("pulse", **meta)
        s = pulse["result"]
        stream.verify(meta["order"], s, prior["signatures"])
        dual = dual or meta["cell"] == "dual"
        require(s["kv"] == 224 << 20 and s["workspace"] == (8_907_264 if dual else 8_394_240), "actor memory")
        if any(s["cpu_io"][2:]):
            faults.append(dict(index=i, **meta, major=s["cpu_io"][2], block_input=s["cpu_io"][3]))
        rows.append(pulse)
    reader.take("after")
    env = reader.finish()
    env.pop("loading_swapouts")
    loads = [r["load_one"] for r in rows]
    env["one_minute_load"] = [min(loads), median(loads), max(loads)]
    require(len(rows) == 160, "pulse coverage")
    return dict(
        environment=env,
        io_events=faults,
        total=stream.summary([r["result"] for r in rows]),
        cells={cell: analyze(rows, cell) for cell in ("target", "dual")},
    )


if __name__ == "__main__":
    folder = Path(sys.argv[2]).resolve()
    if sys.argv[1] == "build":
        require(not (folder / "L").exists() and not (folder / "L.json").exists(), "existing build")
        stage.build(stage.pair.b.trial.REV, folder, "L", instrument=instrument)
        manifest(folder)
    elif sys.argv[1] == "run":
        run(folder, Path(sys.argv[3]).resolve())
    else:
        require(sys.argv[1] == "score", "bad action")
        print(json.dumps(score(folder), indent=2))
