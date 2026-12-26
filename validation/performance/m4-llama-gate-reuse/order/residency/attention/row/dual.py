# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Isolate the shared KV change reached outside the singleton path."""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import edges, pair, panel
from order.residency import score as parent
from order.panel import probe, load, require
from resident import build


def stage(src):
    root = src / "cmd/monolith"
    original = (root / "monolith.go").read_text()
    meta = pair.stage(src)

    # Both functions are identical in the grouped projection revision and F.
    def reference(name):
        start = original.index("func " + name + "[")
        body = original[start : original.index("\n}\n", start) + 3]
        require(body in pair.direct.direct(original), "reference changed")
        return body.replace("attentionSharedKVRange", "referenceSharedKVRange").replace(
            "attendSharedKV", "referenceSharedKV"
        )

    test = root / "dual_attention_test.go"
    test.write_text(
        (HERE / "dual.go.txt").read_text()
        + "\n"
        + reference("attentionSharedKVRange")
        + "\n"
        + reference("attendSharedKV")
    )
    return dict(
        **meta,
        dual=probe.sha(HERE / "dual.go.txt"),
        combined=probe.sha(test),
        design=probe.sha(HERE / "dual.md"),
    )


def schedule():
    for batch in (1, 2):
        for i, arm in pair.schedule(batch, "target"):
            yield dict(Batch=batch, Pair=i, Arm=arm)


def manifest(folder):
    m = load(folder, "J.json")
    ref = pair.manifests()["B"]
    for k in ("revision", "go", "sources", "fixture_sha256", "fixture_files"):
        require(m[k] == ref[k], "source mismatch")
    diag = m["diagnostic"]
    require(
        diag
        == dict(
            **ref["diagnostic"],
            dual=probe.sha(HERE / "dual.go.txt"),
            combined=diag["combined"],
            design=probe.sha(HERE / "dual.md"),
        ),
        "wrong probe",
    )
    require(m == load(HERE / "dual", "J.json"), "wrong build")
    return m


def inputs():
    endpoint, sig = panel.previous.fixture("dual")
    return dict(first=endpoint["endpoint"]["first_logits_sha256"], ids=sig["ids"][:7])


def run(folder, model):
    edges.run_probe(
        folder,
        model,
        manifest(folder),
        "J",
        "dual",
        "dual.log",
        "TestLlamaDualAttention",
        DUAL_ORDER=json.dumps(list(schedule())),
        DUAL_IDS=json.dumps(inputs()["ids"]),
    )


def score(folder):
    env, data = edges.read_probe(folder, manifest(folder), "dual.log")
    header = json.loads(data[0])
    require(header == dict(**inputs(), oracle=header["oracle"]), "wrong parent")
    require(len(bytes.fromhex(header["oracle"])) == 32, "bad hash")
    io = {arm: dict(faults=0, inputs=0) for arm in "FB"}
    groups, controls = [], []
    pending = None
    for order, row in zip(schedule(), map(json.loads, data[1:-1]), strict=True):
        arm = order["Arm"]
        require(row["order"] == order, "wrong order")
        values = {k: row[k] for k in ("ns", "cpu")}
        require(all(type(n) is int and n > 0 for n in values.values()), "invalid time")
        for k in io[arm]:
            require(type(row[k]) is int and row[k] >= 0, "invalid I/O")
            io[arm][k] += row[k]
        if not order["Pair"]:
            continue
        if pending is None:
            pending = arm, values
            continue
        a, first = pending
        pending = None
        if a == arm:
            controls.append(
                dict(batch=order["Batch"], arm=arm, **{k: v / first[k] for k, v in values.items()})
            )
        else:
            groups.append((order["Batch"], {a: first, arm: values}))
    require(pending is None and len(controls) == 8, "incomplete crossover")
    return dict(
        header=header,
        environment=env,
        io=io,
        calls_per_block=7 * 16,
        ratios=parent.compare(groups, "BF", "ratios"),
        controls=controls,
        files={n: probe.sha(folder / n) for n in ("dual.log", "journal.jsonl", "settle.jsonl", "J.json")},
    )


if __name__ == "__main__":
    action, folder = sys.argv[1], Path(sys.argv[2]).resolve()
    if action == "build":
        build(pair.b.trial.REV, folder, "J", instrument=stage)
    elif action == "run":
        run(folder, Path(sys.argv[3]).resolve())
    elif action == "score":
        print(json.dumps(score(folder), indent=2))
    else:
        raise SystemExit("use build OUT, run OUT MODEL or score OUT")
