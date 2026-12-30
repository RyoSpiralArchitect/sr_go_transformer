# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Repeat the direct binary crossover with F as reference and B or Z as candidate."""

from contextlib import ExitStack
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import build as b, panel
from order.residency.attention.confirm import audit, direct, run as original
from order.residency import score as parent
from order.panel import FILES, check, host, load, probe, require, worker
from resident import build


def stage(src):
    # Install only the original common fixture before substituting the
    # hook-free source. Check this final source against the CLI below.
    record = direct.stage(src, "M")
    main = src / "cmd/monolith/monolith.go"
    main.write_text(b.candidate(main.read_text(), "B"))
    subprocess.run(["gofmt", "-w", main], check=True)
    record["runtime"] = probe.sha(main)
    return record


def stage_static(src):
    from order.residency.attention.row import specialize

    record = stage(src)
    record.update(
        runtime=specialize.apply(src), patch=probe.sha(specialize.DELTA), design=probe.sha(HERE / "static.md")
    )
    return record


def protocol(candidate):
    require(candidate in ("B", "Z"), "unknown candidate")
    return probe.sha(HERE / ("static.md" if candidate == "Z" else "pair.md"))


def manifests(candidate="B"):
    protocol(candidate)
    require(load(HERE, "result.json")["decision"]["preferred"] == "B", "different selection")
    f = original.manifests()["F"]
    folder = HERE / "static" if candidate == "Z" else HERE
    gate = load(folder, candidate + ".json")
    if candidate == "Z":
        require(
            gate["diagnostic"]["design"] == protocol(candidate)
            and gate["diagnostic"]["patch"] == probe.sha(HERE / "pending-head.patch"),
            "specialization drift",
        )
    require(
        all(gate[k] == f[k] for k in ("revision", "go", "sources", "fixture_sha256", "fixture_files")),
        "different build or fixture",
    )
    require(all(gate["diagnostic"][k] == f["diagnostic"][k] for k in ("cpu", "mapping")), "different clocks")
    ref = load(folder, "bounds.json")[candidate]["build"]
    require(gate["diagnostic"]["runtime"] == ref["runtime"] != f["diagnostic"]["runtime"], "wrong runtime")
    return {"F": f, "B": gate} if candidate == "B" else {"Z": gate, "F": f}


def schedule(batch, cell, candidate="B"):
    for i, arm in original.schedule(batch, cell):
        yield i, {"M": "F", "F": candidate}[arm]


def order(candidate, reverse):
    builds = manifests(candidate)
    if reverse:
        require(candidate == "Z", "only the fixed F/Z control reverses loading")
        return dict(reversed(list(builds.items()))), probe.sha(HERE / "reversal.md")
    return builds, protocol(candidate)


def run(folder, model, candidate="B", *, reverse=False):
    initial = panel.stable(folder)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "CPU")
    require(shutil.disk_usage(folder).free >= 4 << 30, "insufficient space")
    require(all(probe.sha(model / n) == h for n, h in FILES.items()), "wrong model")
    builds, design = order(candidate, reverse)
    for arm, m in builds.items():
        require(
            load(folder, arm + ".json") == m and probe.sha(folder / arm) == m["binary_sha256"],
            "bad executable",
        )
    for cell, (n, p) in panel.previous.CELLS.items():
        require(
            probe.sha(folder / f"snapshots/{n}-{p}.bin") == panel.previous.fixture(cell)[0]["file_sha256"],
            "parent changed",
        )
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, panel.collect.settle.AC)
            return row["offset"]

        def hold(offset, seconds):
            while True:
                time.sleep(2)
                if save("hold") - offset >= seconds * 1_000_000_000:
                    break

        hold(save("before", initial=initial, protocol=design), 30)
        with ExitStack() as stack:
            private = folder / ".shared-q4"
            private.mkdir(mode=0o700)
            path = private / "values.bin"
            stack.callback(private.rmdir)
            stack.callback(path.unlink, missing_ok=True)
            residents = {}
            for arm, m in builds.items():
                print("loading", arm, flush=True)
                save("load", arm=arm, binary=m["binary_sha256"])
                residents[arm] = stack.enter_context(worker(folder, model, arm, "direct-" + arm))
                size = path.stat().st_size
                require(size == 1344 << 20, "packed size")
                if len(residents) == 2:
                    path.unlink()
                hold(save("loaded", arm=arm, packed_bytes=size), 10)
            for batch in (1, 2):
                for cell in panel.previous.cells(batch):
                    n, p = panel.previous.CELLS[cell]
                    endpoint, sig = panel.previous.fixture(cell)
                    meta = dict(batch=batch, cell=cell)
                    for arm in ("F", candidate):
                        child = residents[arm]
                        value = child.request("load", sessions=n, prefix=p, ids=sig["ids"])
                        save("parent", **meta, arm=arm, loaded=value)
                        require(value == endpoint, "wrong KV")
                    for i, arm in schedule(batch, cell, candidate):
                        sample = residents[arm].request("decode")
                        save("sample", **meta, arm=arm, pair=i, sample=sample)
                        original.validate(sample, sig)
                    for arm in ("F", candidate):
                        child = residents[arm]
                        value = child.request("verify")
                        save("verified", **meta, arm=arm, parent=value)
                        require(value == endpoint["endpoint"], "changed KV")
                    print("complete", batch, cell, flush=True)
        save("after")


def score(folder, candidate="B", *, reverse=False):
    initial = panel.stable(folder)
    path, opener = parent.evaluate.journal(folder)
    with opener(path, "rb") as f:
        return read(list(map(json.loads, f)), initial, candidate, reverse=reverse)


def read(rows, initial, candidate="B", *, reverse=False):
    reader = parent.GuardedJournal(rows)
    builds, design = order(candidate, reverse)
    require(reader.initial == initial and rows[0]["protocol"] == design, "preflight")
    reader.hold(30)
    for arm, m in builds.items():
        reader.take("load", arm=arm, binary=m["binary_sha256"])
        reader.take("loaded", arm=arm, packed_bytes=1344 << 20)
        reader.hold(10)
    cells = {name: [] for name in panel.previous.CELLS}
    io = {"F": [0, 0], candidate: [0, 0]}
    events = []
    fresh = {"1": {}, "2": {}}
    for batch in (1, 2):
        for cell in panel.previous.cells(batch):
            expected, sig = panel.previous.fixture(cell)
            meta = dict(batch=batch, cell=cell)
            for arm in ("F", candidate):
                reader.take("parent", **meta, arm=arm, loaded=expected)
            for i, arm in schedule(batch, cell, candidate):
                row = reader.take("sample", **meta, arm=arm, pair=i)
                original.validate(row["sample"], sig)
                if cell == "target" and i == 0:
                    fresh[str(batch)][arm] = {
                        k: row["sample"][k] for k in ("bytes", "allocations", "workspace_bytes")
                    }
                for step, counters in enumerate(row["sample"]["IO"], 1):
                    if any(counters):
                        events.append(
                            dict(**meta, arm=arm, pair=i, step=step, faults=counters[0], inputs=counters[1])
                        )
                    for k, n in enumerate(counters):
                        io[arm][k] += n
                # The previous summarizer calls its reference M and candidate F.
                cells[cell].append(dict(row, arm={"F": "M", candidate: "F"}[arm]))
            for arm in ("F", candidate):
                reader.take("verified", **meta, arm=arm, parent=expected["endpoint"])
    reader.take("after")
    env = reader.finish()
    env["replays"] = sum(map(len, cells.values()))
    require(env["replays"] == 108, "incomplete comparison")
    summaries = {k: audit.summarize(v, k == "target") for k, v in cells.items()}
    fast = audit.decision(summaries)
    for cell in summaries.values():
        for series in (cell["arms"], *cell["passes"].values()):
            series[candidate] = series.pop("F")
            series["F"] = series.pop("M")
        for control in cell["controls"]:
            control["arm"] = {"M": "F", "F": candidate}[control["arm"]]
    ratios = summaries["target"]["ratios"]
    tests = {k: ratios[k]["ratio"] <= 1.02 for k in ("total", "typical", "cpu")}
    tests.update(
        maximum=ratios["maximum"]["ratio"] <= 1.05, strata=max(ratios["total"]["strata"].values()) <= 1.03
    )
    tests.update({k: summaries[k]["ratios"]["total"]["ratio"] <= 1.05 for k in ("short", "dual")})
    tests["io"] = not any(sum(counts) for counts in io.values())
    fast["checks"]["io"] = tests["io"]
    fast["passed"] = all(fast["checks"].values())
    return dict(
        environment=env,
        first_target=fresh,
        io=io,
        io_events=events,
        checks=tests,
        passed=all(tests.values()),
        speed=fast,
        cells=summaries,
    )


if __name__ == "__main__":
    action, folder = sys.argv[1], Path(sys.argv[2]).resolve()
    extra = sys.argv[4:] if action == "run" else sys.argv[3:]
    require(extra in ([], ["Z"]), "optional last argument must be Z")
    candidate = "Z" if extra else "B"
    if action == "build":
        build(b.trial.REV, folder, candidate, instrument=stage_static if candidate == "Z" else stage)
    elif action == "run":
        run(folder, Path(sys.argv[3]).resolve(), candidate)
    elif action == "score":
        print(json.dumps(score(folder, candidate), indent=2))
    else:
        raise SystemExit("use build OUT, run OUT MODEL or score OUT")
