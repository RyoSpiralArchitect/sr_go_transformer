# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Wait for a new stable window and independently check a guarded stop."""

from pathlib import Path
import gzip
import json
import os
import shutil
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import observe, reference as ref
from order.panel import host, probe, require


def quiet(window, limit=10):
    return ref.panel.restart.ready(window) and all(
        0 <= r["load_one"] <= limit <= r["logical_cpus"] == 10 for r in window
    )


def wait(folder, limit=10, free=50):
    start = time.monotonic_ns()
    rows = []
    processors = int(probe.command("/usr/sbin/sysctl", "-n", "hw.logicalcpu"))
    require(processors == 10, "different M4 topology")
    with (folder / "settle.jsonl").open("x", buffering=1) as f:
        for i in range(360):
            row = dict(
                elapsed_ns=time.monotonic_ns() - start,
                **host(),
                load_one=os.getloadavg()[0],
                logical_cpus=processors,
                free_mib=shutil.disk_usage(folder).free >> 20,
            )
            print(json.dumps(row, separators=(",", ":")), file=f)
            rows.append(row)
            # Avoid handing off to a loader that would immediately fail its
            # existing storage preflight. Storage is sampled outside timing.
            if (
                quiet(rows[-13:], limit)
                and row["free_mib"] >= 4096
                and all(v["memory"]["free_percent"] >= free for v in rows[-13:])
            ):
                print("stable power, swap and load", flush=True)
                return
            time.sleep(5)
    raise RuntimeError("no stable load and storage window")


def check(folder, limit=10):
    window = list(map(json.loads, (folder / "settle.jsonl").read_text().splitlines()))[-13:]
    require(quiet(window, limit), "unstable load before restart")
    return ref.panel.stable(folder)


def admission(folder, rows=None):
    """For N only, require free memory through the hold before the first load."""
    window = list(map(json.loads, (folder / "settle.jsonl").read_text().splitlines()))[-13:]
    if rows is None:
        rows = list(map(json.loads, (folder / "journal.jsonl").read_text().splitlines()))
    start = []
    for row in rows:
        if row["event"] not in ("before", "hold"):
            break
        start.append(row)
    require(
        len(start) >= 2 and start[-1]["offset"] - start[0]["offset"] >= 30_000_000_000,
        "incomplete admission hold",
    )
    require(all(v["memory"]["free_percent"] >= 60 for v in window + start), "insufficient load headroom")


def stopped_load(folder=HERE / "admission", *, second=False):
    from order.residency.attention.row.waits import private

    with gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        rows = list(map(json.loads, f))
    reader = ref.pair.parent.GuardedJournal(rows)
    require(
        reader.initial == check(folder, 6)
        and reader.initial["free_percent"] >= 60
        and rows[0]["protocol"] == private.plan("N"),
        "wrong admission protocol",
    )
    reader.hold(30)
    builds = private.manifests(folder, "ZN")
    arm = "N" if second else "Z"
    if second:
        admission(folder, rows)
        reader.take("load", arm="Z", binary=builds["Z"]["binary_sha256"])
        z = reader.take("loaded", arm="Z", storage="heap")
        require(z["memory"]["free_percent"] >= 48, "unexpected low memory at first load")
        reader.hold(10)
    start = reader.take("load", arm=arm, binary=builds[arm]["binary_sha256"])
    try:
        reader.take("loaded", arm=arm, storage="heap")
    except ValueError as exc:
        require(str(exc) == "memory guard" and not list(reader.stream), "wrong stop")
    else:
        raise ValueError("load stop missing")
    end = rows[-1]["memory"]
    require(
        end["swapouts"] > reader.initial["swapouts"]
        and (second or end["free_percent"] < 48)
        and not any(r["event"] == "sample" for r in rows),
        "stop drift",
    )
    result = dict(
        preflight=reader.initial,
        before_load=start["memory"],
        after_load=end,
        swapout_delta=end["swapouts"] - reader.initial["swapouts"],
        replays=0,
        files={k: probe.sha(folder / k) for k in ("Z.json", "N.json", "settle.jsonl", "journal.jsonl.gz")},
    )
    if second:
        result.update(load_order="ZN", free_mib=[start["free_mib"], rows[-1]["free_mib"]])
    return result


def interrupted(folder=HERE / "interrupted"):
    info = observe.manifest(folder, "J")
    with gzip.open(folder / "journal.jsonl.gz", "rt") as f:
        records = list(map(json.loads, f))
    reader = ref.pair.parent.GuardedJournal(records)
    require(
        records[0]["protocol"] == observe.protocol("J") and reader.initial == ref.panel.stable(folder),
        "preflight",
    )
    reader.hold(30)
    reader.take("load", mode="J", binary=info["binary_sha256"])
    reader.take("loaded", mode="J")
    reader.hold(10)
    completed = 0
    checks = 0
    durations = []
    for batch, cell in observe.cells("J"):
        expected, sig = ref.fixture(cell)
        meta = dict(batch=batch, cell=cell)
        reader.take("parent", **meta, loaded=expected)
        for kind, index, arm in observe.schedule("J", batch, cell):
            last = records[-1]
            try:
                row = reader.take("sample", **meta, kind=kind, group=index, arm=arm)
            except ValueError as exc:
                require(str(exc) == "memory guard" and not list(reader.stream), "wrong failure")
                require(
                    reader.initial["swapouts"] == 2369085
                    and last["memory"] == dict(free_percent=46, swapouts=2404921),
                    "stop drift",
                )
                ref.pair.original.validate(last["sample"], sig)
                durations.append(last["sample"])
                largest = max(durations, key=lambda s: sum(s["ns"]))
                require(completed == 89 and checks == 5, "unexpected coverage")
                return dict(
                    replays=completed + 1,
                    forwards=7 * (completed + 1),
                    verified_parents=checks,
                    initial_swapouts=reader.initial["swapouts"],
                    final_swapouts=last["memory"]["swapouts"],
                    longest_ns=sum(largest["ns"]),
                    longest_cpu_ns=sum(map(sum, largest["CPU"])),
                    files={
                        name: probe.sha(folder / name)
                        for name in ("settle.jsonl", "journal.jsonl.gz", "J.json")
                    },
                )
            ref.pair.original.validate(row["sample"], sig)
            durations.append(row["sample"])
            completed += 1
        reader.take("verified", **meta, parent=expected["endpoint"])
        checks += 1
    raise ValueError("missing stop")


if __name__ == "__main__":
    wait(Path(sys.argv[1]).resolve(), *map(int, sys.argv[2:]))
