# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Isolate the joined first layer at opposite ends of two adjacent pages."""

import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import build as b, panel, report
from order.residency import score as parent
from order.panel import FILES, check, host, probe, load, require
from resident import build, prior


def stage(src):
    meta = b.stage(src)
    path = src / "cmd/monolith/row_edges_test.go"
    path.write_bytes((HERE / "edges.go.txt").read_bytes())
    return dict(**meta, edges=probe.sha(path), design=probe.sha(HERE / "edges.md"))


def schedule():
    for batch in (1, 2):
        orders = {i: [] for i in range(13)}
        for kind, index, arm in panel.schedule(batch, "target"):
            if kind != "control":
                orders[index].append(arm)
        for i, arms in orders.items():
            pos = [1023, 1024]
            if (i + batch) % 2 == 0:
                pos.reverse()
            for p in pos:
                for a in arms:
                    yield dict(Batch=batch, Pair=i, Pos=p, Arm=a)


def validate(folder, manifest):
    ref = load(HERE, "T.json")
    require(
        all(ref[k] == manifest[k] for k in ("revision", "go", "sources", "fixture_sha256", "fixture_files")),
        "different source",
    )
    require(
        manifest["diagnostic"]
        == dict(
            **ref["diagnostic"], edges=probe.sha(HERE / "edges.go.txt"), design=probe.sha(HERE / "edges.md")
        ),
        "wrong probe",
    )
    require(manifest == load(folder, "E.json"), "manifest drift")


def run(folder, model):
    manifest = load(HERE / "edges", "E.json")
    validate(folder, manifest)
    run_probe(
        folder,
        model,
        manifest,
        "E",
        "target",
        "edges.log",
        "TestLlamaRowEdges",
        ROW_EDGE_ORDER=json.dumps(list(schedule())),
    )


def run_probe(folder, model, manifest, binary, cell, log, test, **inputs):
    initial = panel.stable(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "CPU")
    require(probe.sha(folder / binary) == manifest["binary_sha256"], "wrong binary")
    require(all(probe.sha(model / n) == h for n, h in FILES.items()), "wrong model")
    n, p = panel.previous.CELLS[cell]
    require(
        probe.sha(folder / f"snapshots/{n}-{p}.bin") == panel.previous.fixture(cell)[0]["file_sha256"],
        "bad snapshot",
    )
    env = dict(
        probe.isolated_go_environment(),
        MONOLITH_RESIDENT_MODEL=str(model),
        MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),
        MONOLITH_FIXED_SNAPSHOTS=str(folder / "snapshots"),
        GOMEMLIMIT="512MiB",
        **inputs,
    )
    start = time.monotonic_ns()
    with (
        (folder / "journal.jsonl").open("x", buffering=1) as journal,
        (folder / log).open("xb") as out,
    ):

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, panel.collect.settle.AC)

        save("before", initial=initial, binary=manifest["binary_sha256"])
        proc = subprocess.Popen(
            [folder / binary, f"-test.run=^{test}$", "-test.timeout=4m"],
            env=env,
            cwd=HERE.parents[6],
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            while True:
                try:
                    code = proc.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    save("running")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
        save("after", code=code)
        require(code == 0, "kernel test failed")


def score(folder):
    manifest = load(HERE / "edges", "E.json")
    validate(folder, manifest)
    env, data = read_probe(folder, manifest, "edges.log")
    return summarize(folder, env, data)


def read_probe(folder, manifest, log):
    initial = panel.stable(folder)
    rows = list(map(json.loads, (folder / "journal.jsonl").read_text().splitlines()))
    reader = parent.GuardedJournal(rows)
    require(reader.initial == initial and rows[0]["binary"] == manifest["binary_sha256"], "preflight")
    for _ in rows[1:-1]:
        reader.take("running")
    reader.take("after", code=0)
    env = reader.finish()
    data = (folder / log).read_text().splitlines()
    require(data[-1] == "PASS", "incomplete execution")
    return env, data


def summarize(folder, env, data):
    header = json.loads(data[0])
    snap = load(panel.previous.PARENT, "export-1-1024.json")
    require(
        header["prompt"] == snap["prepare"]["prompt_sha256"]
        and header["first"] == snap["endpoint"]["first_logits_sha256"]
        and [header["id"]] == snap["endpoint"]["ids"],
        "wrong token boundary",
    )
    groups = {1023: [], 1024: []}
    for expected, s in zip(schedule(), map(json.loads, data[1:-1]), strict=True):
        arm = expected["Arm"]
        require(s["order"] == expected and s["calls"] == 32 and s["scratch"] == b.SCRATCH[arm], "wrong work")
        require(all(type(s[k]) is int and s[k] > 0 for k in ("ns", "cpu")), "clock")
        if expected["Pair"] == 0:
            continue
        series = groups[expected["Pos"]]
        index = (expected["Batch"] - 1) * 12 + expected["Pair"] - 1
        if index == len(series):
            series.append((expected["Batch"], {}))
        series[index][1][arm] = dict(elapsed=s["ns"], cpu=s["cpu"])
    results = {}
    for pos, series in groups.items():
        results[str(pos)] = {key: parent.compare(series, key, "ratios") for key in report.CONTRASTS}
    return dict(
        header=header,
        environment=env,
        matched_blocks=192,
        repeats=32,
        comparisons=results,
        files={n: probe.sha(folder / n) for n in ("edges.log", "journal.jsonl", "settle.jsonl", "E.json")},
    )


if __name__ == "__main__":
    action, folder = sys.argv[1], Path(sys.argv[2]).resolve()
    if action == "build":
        build(b.trial.REV, folder, "E", instrument=stage)
    elif action == "run":
        run(folder, Path(sys.argv[3]).resolve())
    elif action == "score":
        print(json.dumps(score(folder), indent=2))
    else:
        raise SystemExit("use build OUT, run OUT MODEL or score OUT")
