# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A matched engine correctness check on warm, shared 1,023-token prefixes."""

from pathlib import Path
from statistics import median
import gzip
import json
import sys
import hashlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import reference as ref, report, stage, headroom
from order.residency.attention.confirm.cli import prepare
from order.panel import load, probe, require, worker


def plan():
    return probe.sha(HERE / "stream.md")


def prompt():
    refdata = load(prepare.HERE, "config.json")
    require(probe.sha(prepare.prior.CORPUS) == refdata["corpus_sha256"], "wrong corpus")
    docs = load(prepare.prior.CORPUS.parent, prepare.prior.CORPUS.name)["evaluation_documents"]
    words = (" ".join(d["text"] for d in docs) + " ").split() * 8
    value = " ".join(words[: refdata["words"]]) + " and" * refdata["padding"]
    require(hashlib.sha256(value.encode()).hexdigest() == refdata["prompt_sha256"], "prompt drift")
    return value


def instrument(src, arm):
    metadata = stage.stage(src, arm)
    base = src / "cmd/monolith"
    harness = base / "fixed_resident_test.go"
    code = harness.read_text()
    code = stage.rep(code, "trialLongest+contextSweepSteps, 8192,", "1152, 8192,")
    # Selector fixtures already use the private heap.
    if arm not in stage.SELECTORS:
        code = stage.rep(code, "\tdefer mapResident(t, m)()\n", "")
    require("defer mapResident(t, m)()" not in code, "unexpected mapping")
    code = code[: code.index("var corpus struct {")] + "runLive(t,m,tok)\n}\n"
    harness.write_text(stage.export.formatted(code))
    with (base / "fixed_stream_test.go").open("x") as f:
        f.write((HERE / "stream.go.txt").read_text())
    metadata.update(storage="heap", stream=plan())
    return metadata


def policy(block):
    require(block in (1, 2, 3, 4), "bad block")
    expected = load(HERE, "handoff.json")["J"]["selected"] or "P"
    return "Z" if block in (1, 4) else expected


def build(root):
    for arm in (policy(1), policy(2)):
        require(not (root / arm).exists(), "existing binary")
        stage.build(stage.pair.b.trial.REV, root, arm, instrument=lambda src: instrument(src, arm))


def manifest(root, arm):
    info = load(root, arm + ".json")
    orig = ref.pair.manifests("Z")["Z"]
    diag = info["diagnostic"]
    verified = load(HERE, "verified-handoff.json" if arm in "DE" else "verified.json")[arm]
    require(
        all(info[k] == orig[k] for k in ("revision", "go", "sources", "fixture_sha256"))
        and diag["policy"] == arm
        and diag["runtime"] == verified["runtime"]
        and diag["stream"] == plan()
        and diag["storage"] == "heap"
        and info["fixture_files"]["fixed_stream_test.go"] == probe.sha(HERE / "stream.go.txt"),
        "wrong stream manifest",
    )
    return info


def schedule(block):
    yield from (("warm", x) for x in ("A", "B", "AB"))
    orders = ["A", "AB", "BA", "B", "BA", "AB"] * 2
    for order in orders if block % 2 else orders[::-1]:
        yield "mixed", order


def verify(order, result, seen, *, tokens=8):
    n = len(order)
    require(
        result["input"] == result["released"] == len(result["streams"]) == n
        and result["prefix"] == n * 1023
        and result["prefix_bytes"] == 112 << 20
        and tokens <= result["ticks"] <= tokens * n
        and result["workspace"] > 0
        and result["kv"] > 0,
        "invalid pulse",
    )
    require(
        len(result["cpu_io"]) == 4 and all(type(v) is int and v >= 0 for v in result["cpu_io"]),
        "process counters",
    )
    for p, r in zip(order, result["streams"]):
        ns = r["Received"]
        require(
            not r["Error"]
            and len(ns) == tokens
            and all(type(v) is int and v > 0 for v in ns)
            and ns == sorted(ns)
            and ns[-1] <= result["ns"],
            "stream reception",
        )
        sig = [r["IDs"], r["Completion"]]
        require(all(report.sha(x) for x in sig) and seen.setdefault(p, sig) == sig, "stream output drift")


def run(folder, model, block):
    arm = policy(block)
    info = manifest(folder, arm)
    require(
        probe.sha(folder / arm) == info["binary_sha256"] and probe.command("go", "version") == info["go"],
        "wrong binary",
    )
    initial = ref.preflight(folder, model, ())
    require(initial == headroom.check(folder), "stream preflight")
    seen = {}
    r = ref.Recorder(folder / "journal.jsonl", initial)
    with r.log:
        r.hold(r.save("before", initial=initial, protocol=plan()), 30)
        r.save("load", block=block, arm=arm, binary=info["binary_sha256"])
        print("loading", block, arm, flush=True)
        with worker(folder, model, arm, "live") as child:
            r.hold(r.save("loaded", arm=arm), 10)
            endpoint = child.request("prepare", prompt=prompt())
            r.save("primed", endpoint=endpoint)
            require(endpoint["prefix"] == 112 << 20 and report.sha(endpoint["ids"]), "invalid prefix")
            print("primed", block, arm, flush=True)
            for kind, order in schedule(block):
                result = child.request("stream", order=["AB".index(p) for p in order])
                r.save("pulse", kind=kind, order=order, result=result)
                verify(order, result, seen)
        r.save("after")
    print("verified", block, arm, flush=True)


def summary(samples, *, tokens=8):
    replies = [r for s in samples for r in s["streams"]]
    timestamps = [r["Received"] for r in replies]
    gaps = [b - a for v in timestamps for a, b in zip(v, v[1:])]
    paired = sum(len(s["streams"]) * tokens - s["ticks"] for s in samples)
    elapsed = sum(s["ns"] for s in samples)
    cpu_io = list(map(sum, zip(*(r["cpu_io"] for r in samples))))
    return dict(
        pulses=len(samples),
        streams=len(replies),
        paired_ticks=paired,
        ticks=sum(s["ticks"] for s in samples),
        first=report.parent.distribution([v[0] for v in timestamps]),
        gaps=dict(**report.parent.distribution(gaps), maximum_ns=max(gaps)),
        last_event=report.parent.distribution(
            [max(r["Received"][-1] for r in s["streams"]) for s in samples]
        ),
        median_release_ns=median(s["ns"] for s in samples),
        elapsed_sum_ns=elapsed,
        cpu_io=cpu_io,
        cpu_per_wall=sum(cpu_io[:2]) / elapsed,
        median_cpu_ns=median(sum(s["cpu_io"][:2]) for s in samples),
    )


def score(root):
    seen, measurements, records = {}, {}, []
    ids = None
    for block in (1, 2, 3, 4):
        folder = root / str(block)
        arm = policy(block)
        info = manifest(folder, arm)
        raw = folder / "journal.jsonl"
        with raw.open() if raw.is_file() else gzip.open(folder / "journal.jsonl.gz", "rt") as f:
            rows = list(map(json.loads, f))
        reader = report.parent.GuardedJournal(rows)
        require(reader.initial == headroom.check(folder) and rows[0]["protocol"] == plan(), "bad preflight")
        reader.hold(30)
        reader.take("load", block=block, arm=arm, binary=info["binary_sha256"])
        reader.take("loaded", arm=arm)
        reader.hold(10)
        state = reader.take("primed")["endpoint"]
        if ids is None:
            ids = state["ids"]
        require(report.sha(ids) and state == dict(ids=ids, prefix=112 << 20), "different inputs")
        totals = []
        block_samples = {1: [], 2: []}
        loads = []
        for kind, order in schedule(block):
            rec = reader.take("pulse", kind=kind, order=order)
            result = rec["result"]
            verify(order, result, seen)
            totals.append(result)
            if kind == "mixed":
                measurements.setdefault((arm, len(order)), []).append(result)
                block_samples[len(order)].append(result)
                loads.append(rec["load_one"])
        reader.take("after")
        env = reader.finish()
        env.pop("loading_swapouts")
        records.append(
            dict(
                arm=arm,
                block=block,
                environment=env,
                measured={str(n): summary(group) for n, group in block_samples.items()},
                load_one=[min(loads), median(loads), max(loads)],
                kv_bytes=sorted({r["kv"] for r in totals}),
                workspace_bytes=sorted({r["workspace"] for r in totals}),
                workspace_by_pulse=[r["workspace"] for r in totals],
                **summary(totals),
            )
        )
    require(seen["A"] != seen["B"], "no distinct completion")
    arms = {a: {str(n): summary(measurements[a, n]) for n in (1, 2)} for a in (policy(1), policy(2))}
    return dict(prompts=ids, signatures=seen, blocks=records, measured=arms)


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve()
    if sys.argv[2] == "build":
        build(path)
    elif sys.argv[2] == "score":
        print(json.dumps(score(path), indent=2))
    else:
        run(path, Path(sys.argv[3]).resolve(), int(sys.argv[2]))
