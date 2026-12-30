# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check all three forward methods in one loaded streaming engine."""

from itertools import groupby
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
if __package__:
    from . import make, sweep
else:
    import make
    import sweep
from order.residency.attention.row.waits import long_stream as long, shared, stage, stream
from order.panel import load, probe, require

NAME = "sustained"
SELECT = """case "stream":
    switch req.Arm {
    case "N": selectedStream.Store(compactStream)
    case "A":
        if attentionThreeValuePage == nil { t.Fatal("missing native page kernel") }
        selectedStream.Store(nativeStream)
    case "Z": selectedStream.Store(loanStream)
    default: t.Fatal("bad policy")
    }"""


def plan():
    return probe.sha(HERE / "streams.md")


def schedule():
    for (_, kind, _, _), pair in groupby(
        long.schedule(), lambda v: (v["batch"], v["kind"], v["cell"], v["pair"])
    ):
        x, y = pair
        require(x["order"] == y["order"], "different client order")
        if kind == "mixed":
            arms = sweep.MIXED[x["pair"] - 1]
            if x["batch"] == 2:
                arms = arms[::-1]
        elif kind == "warm":
            arms = "NAZ"
        else:
            require(kind == "control", "unknown launch")
            arms = "AA" if x["batch"] == 1 else "ZZNN"
        for arm in arms:
            yield dict(x, arm=arm)


def instrument(src):
    diag = stream.instrument(src, "N")
    main = src / make.MAIN
    n, sources = make.install(main)
    native = probe.sha(main)
    require(native == load(HERE, "sources.json")[make.MAIN], "different runtime")
    long.attach(main)
    path = main.with_name("fixed_stream_test.go")
    path.write_text(long.driver(path.read_text(), SELECT))
    z = shared.export.standalone("Z")[make.MAIN]
    require(shared.checksums(z) == diag["reference"], "Z drift")
    with path.with_name("fixed_reference_test.go").open("x") as f:
        f.write(stage.export.formatted(shared.reference(z) + "\n" + make.compact_control(n)))
    with path.with_name("fixed_dispatch_test.go").open("x") as f:
        f.write((HERE / "dispatch.go.txt").read_text())
    return dict(
        **diag, compiled=probe.sha(main), native=native, kernel=sources, order=plan(), driver=probe.sha(path)
    )


def manifest(root):
    info = load(root, NAME + ".json")
    base = make.manifest(HERE / "forward")
    prev = long.manifest(long.HERE / "long")
    require(
        all(info[k] == base[k] == prev[k] for k in ("revision", "go", "sources", "fixture_sha256")),
        "different checkout",
    )
    files = info["fixture_files"]
    diag = info["diagnostic"]
    require(
        set(files) == set(prev["fixture_files"])
        and files["fixed_comparison_test.go"] == base["fixture_files"]["fixed_comparison_test.go"]
        and files["fixed_reference_test.go"] == base["fixture_files"]["fixed_reference_test.go"]
        and files["fixed_resident_test.go"] == prev["fixture_files"]["fixed_resident_test.go"]
        and files["fixed_dispatch_test.go"] == probe.sha(HERE / "dispatch.go.txt")
        and files["fixed_stream_test.go"] == diag["driver"],
        "fixture drift",
    )
    require(
        diag["order"] == plan()
        and diag["kernel"] == base["diagnostic"]["kernel"]
        and diag["native"] == base["diagnostic"]["compiled"]
        and diag["compiled"] != diag["native"]
        and all(
            diag[k] == v for k, v in prev["diagnostic"].items() if k not in ("driver", "order", "compiled")
        ),
        "source drift",
    )
    return info


def score(folder):
    summary, pulses = long.read(folder, manifest(folder), plan(), schedule(), "ZNA")
    require(len(pulses) == 69 and summary["total"]["streams"] == 114, "incomplete sequence")
    return dict(
        **summary,
        by_reference={
            ref: {cell: long.analyze(pulses, cell, "A" + ref) for cell in ("single", "dual")} for ref in "ZN"
        },
    )


if __name__ == "__main__":
    action = sys.argv[1]
    folder = Path(sys.argv[2]).resolve()
    if action == "build":
        require(not any((folder / f).exists() for f in (NAME, NAME + ".json")), "already built")
        stage.build(stage.pair.b.trial.REV, folder, NAME, instrument=instrument)
        manifest(folder)
    elif action == "run":
        require(
            all(
                c["cells"]["dual"]["ratios"]["total"]["ratio"] < 1
                for r in sweep.score(HERE)["runs"].values()
                for c in r["by_reference"].values()
            ),
            "no dual signal",
        )
        long.collect(folder, Path(sys.argv[3]).resolve(), NAME, manifest(folder), plan(), schedule())
    else:
        require(action == "score", "unknown command")
        print(json.dumps(score(folder), indent=2))
