# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Matched, sustained Engine.Stream calls on a single private model."""

import gzip
from itertools import groupby
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import (
    headroom,
    matched,
    report,
    service,
    shared,
    stage,
    stream,
    reference as ref,
)
from order.panel import load, probe, require, worker

NAME = "long"
TOKENS = 64
PRIOR = HERE / "sustained"


def plan():
    return probe.sha(HERE / "long.md")


def driver(code):
    # Keep the original stream collector and its model and release checks.
    rep = stage.rep
    code = rep(code, "Op, Prompt string", "Op, Prompt, Arm string")
    code = rep(
        code,
        'case "stream":',
        """case "stream":
            if req.Arm!="Z" && req.Arm!="N" { t.Fatal("bad policy") }
            requestControl.Store(req.Arm=="Z")""",
    )
    code = rep(code, "s.MaxTokens = 0, 1, 8", f"s.MaxTokens = 0, 1, {TOKENS}")
    code = rep(code, "len(ids) != 8", "len(ids) != s.MaxTokens")
    code = rep(code, "out.CompletionTokens != 8", "out.CompletionTokens != s.MaxTokens")
    code = rep(code, "!= 8*n", "!= int64(s.MaxTokens)*n")
    code = rep(code, "type liveResponse struct {", "type liveResponse struct {\nFull, Text string")
    # Match the earlier Python encoding for 64 IDs and Go encoding for the first eight.
    code = rep(
        code,
        "response.IDs = digestLive(ids)",
        """response.IDs = digestLive(ids[:8])
    data,err:=json.Marshal(ids)
    if err!=nil { return liveResponse{Error:err.Error()} }
    response.Full=fmt.Sprintf("%x",sha256.Sum256([]byte(strings.ReplaceAll(string(data),",",", "))))
    response.Text=fmt.Sprintf("%x",sha256.Sum256([]byte(out.Text)))""",
    )
    return stage.export.formatted(code)


def instrument(src):
    diag = stream.instrument(src, "N")
    main = src / stage.specialize.MAIN
    code = main.read_text()
    verified = load(HERE, "verified-compact.json")
    z = shared.export.standalone("Z")[stage.specialize.MAIN]
    require(shared.checksums(z) == verified["Z"]["runtime"] == diag["reference"], "wrong control")
    require(probe.sha(main) == verified["N"]["runtime"] == diag["runtime"], "wrong candidate")
    marker = "executor := newKernelExecutor(e.Config.KernelWorkers)\n\tvar workspace decodeWorkspace"
    actor = marker + "\n\tvar dispatch streamDispatch"
    old = "logits, err = e.Model.prefillSelected(e.ctx,"
    new = "logits, err = dispatch.forward(e.Model, e.ctx,"
    text = stage.export.formatted(stage.rep(stage.rep(code, marker, actor), old, new))
    require(stage.rep(stage.rep(text, actor, marker), new, old) == code, "actor drift")
    main.write_text(text)
    path = main.parent / "fixed_stream_test.go"
    path.write_text(driver(path.read_text()))
    with path.with_name("fixed_reference_test.go").open("x") as f:
        f.write(shared.reference(z))
    with path.with_name("fixed_dispatch_test.go").open("x") as f:
        f.write((HERE / "long.go.txt").read_text())
    return dict(**diag, compiled=probe.sha(main), order=plan(), driver=probe.sha(path))


def manifest(root):
    info = load(root, NAME + ".json")
    base = load(HERE / "one" / "ZN", "shared.json")
    original = base["diagnostic"]
    diag = info["diagnostic"]
    files = info["fixture_files"]
    require(
        all(info[k] == base[k] for k in ("revision", "go", "sources", "fixture_sha256")), "wrong baseline"
    )
    require(
        diag["order"] == plan()
        and diag["stream"] == stream.plan()
        and diag["storage"] == "heap"
        and diag["policy"] == "N"
        and diag["protocol"] == stage.design("N")
        and diag["compiled"] != diag["runtime"] == original["runtime"]
        and diag["reference"] == original["control"]
        and diag["cpu"] == original["cpu"],
        "changed policies",
    )
    prior = base["fixture_files"]
    require(
        set(files) == set(prior) | {"fixed_stream_test.go", "fixed_dispatch_test.go"}
        and all(files[k] == v for k, v in prior.items() if k != "fixed_resident_test.go"),
        "control source drift",
    )
    require(
        files["fixed_reference_test.go"] == base["fixture_files"]["fixed_reference_test.go"]
        and files["fixed_stream_test.go"] == diag["driver"]
        and files["fixed_dispatch_test.go"] == probe.sha(HERE / "long.go.txt"),
        "stream fixture drift",
    )
    return info


def schedule():
    for meta in service.schedule():
        yield {**meta, "arm": "N" if meta["arm"] == "S" else "Z"}


def verify(meta, s, seen):
    keys = meta["order"]
    stream.verify(keys, s, seen, tokens=TOKENS)
    prior = load(PRIOR, "result.json")["signatures"]
    for k, r in zip(keys, s["streams"]):
        expected = prior["64" + k]
        require(
            expected == dict(completion=TOKENS, finish="length", ids=r["Full"], text=r["Text"])
            and r["IDs"] == load(HERE / "live", "result.json")["signatures"][k][0],
            "different generated tokens",
        )
        times = r["Received"]
        require(all(a < b for a, b in zip(times, times[1:])), "nonpositive gap")
    require(s["prefix_bytes"] <= s["kv"] <= 1024 << 20 and s["workspace"] > 0, "invalid memory")


def run(folder, model):
    info = manifest(folder)
    require(
        probe.sha(folder / NAME) == info["binary_sha256"] and probe.command("go", "version") == info["go"],
        "wrong binary",
    )
    initial = ref.preflight(folder, model, ())
    require(initial == headroom.check(folder, 6) and initial["free_percent"] >= 60, "headroom")
    rec = ref.Recorder(folder / "journal.jsonl", initial)
    prior = load(HERE / "live", "result.json")
    seen = {}
    with rec.log:
        rec.hold(rec.save("before", initial=initial, protocol=plan()), 30)
        headroom.admission(folder)
        rec.save("load", binary=info["binary_sha256"])
        with worker(folder, model, NAME, "live") as child:
            rec.hold(rec.save("loaded"), 10)
            endpoint = child.request("prepare", prompt=stream.prompt())
            rec.save("primed", endpoint=endpoint)
            require(endpoint == dict(ids=prior["prompts"], prefix=112 << 20), "different prompts")
            for meta in schedule():
                response = child.request(
                    "stream", order=["AB".index(k) for k in meta["order"]], arm=meta["arm"]
                )
                rec.save("pulse", **meta, result=response)
                verify(meta, response, seen)
        rec.save("after")


def measures(s):
    end = [max(reply["Received"][i] for reply in s["streams"]) for i in (7, -1)]
    return dict(**matched.quantities(s), eighth=end[0], final=end[1], after_eight=end[1] - end[0])


def analyze(rows, cell):
    runs = [r for r in rows if r["cell"] == cell and r["kind"] != "warm"]
    pairs = []
    controls = []
    for (batch, kind, _), seq in groupby(runs, key=lambda v: (v["batch"], v["kind"], v["pair"])):
        x, y = seq
        require(x["order"] == y["order"], "different client order")
        if kind == "control":
            require(x["arm"] == y["arm"], "bad repeat")
            controls.append(dict(batch=batch, arm=x["arm"], ratio=y["result"]["ns"] / x["result"]["ns"]))
        else:
            require({x["arm"], y["arm"]} == {"Z", "N"}, "not a mixed pair")
            pairs.append((batch, {r["arm"]: measures(r["result"]) for r in (x, y)}))
    require((len(pairs), len(controls)) == ((12, 2) if cell == "dual" else (8, 0)), "pair coverage")
    arms = {
        a: stream.summary(
            [r["result"] for r in runs if r["kind"] == "mixed" and r["arm"] == a], tokens=TOKENS
        )
        for a in "ZN"
    }
    return dict(arms=arms, comparisons=matched.comparison(pairs, "NZ"), controls=controls)


def score(folder):
    info = manifest(folder)
    raw = folder / "journal.jsonl"
    with raw.open() if raw.is_file() else gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        rows = list(map(json.loads, f))
    reader = report.parent.GuardedJournal(rows)
    require(reader.initial == headroom.check(folder, 6) and rows[0]["protocol"] == plan(), "bad preflight")
    reader.hold(30)
    headroom.admission(folder, rows)
    reader.take("load", binary=info["binary_sha256"])
    reader.take("loaded")
    reader.hold(10)
    reader.take("primed", endpoint=dict(ids=load(HERE / "live", "result.json")["prompts"], prefix=112 << 20))
    pulses, seen, io = [], {}, []
    for i, meta in enumerate(schedule(), 1):
        p = reader.take("pulse", **meta)
        s = p["result"]
        verify(meta, s, seen)
        if any(s["cpu_io"][2:]):
            io.append(dict(launch=i, io=s["cpu_io"][2:]))
        pulses.append(p)
    reader.take("after")
    env = reader.finish()
    loads = [r["load_one"] for r in pulses]
    env["one_minute_load"] = [min(loads), median(loads), max(loads)]
    require(len(pulses) == 46, "launch count")
    high = {
        a: {
            k: max(r["result"][k] for r in pulses if r["arm"] == a)
            for k in ("workspace", "kv", "prefix_bytes")
        }
        for a in "ZN"
    }
    return dict(
        environment=env,
        io_events=io,
        high_water=high,
        total=stream.summary([r["result"] for r in pulses], tokens=TOKENS),
        cells={c: analyze(pulses, c) for c in ("single", "dual")},
    )


if __name__ == "__main__":
    action = sys.argv[1]
    folder = Path(sys.argv[2]).resolve()
    if action == "build":
        require(not (folder / NAME).exists() and not (folder / (NAME + ".json")).exists(), "already built")
        stage.build(stage.pair.b.trial.REV, folder, NAME, instrument=instrument)
        manifest(folder)
    elif action == "run":
        run(folder, Path(sys.argv[3]).resolve())
    else:
        require(action == "score", "unknown command")
        print(json.dumps(score(folder), indent=2))
