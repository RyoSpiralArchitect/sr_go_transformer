# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Reduce job clocks after shape and identity checks. Never publish raw Go traces."""

from collections import Counter
import gzip
import json
import lzma
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import observe
from order.panel import probe, require

PATH = ("before", "entry", "body", "tail")
COLUMNS = (
    "groups",
    *PATH,
    "span",
    "enqueue",
    "spread",
    "lag",
    "work",
    "max_lag",
    "repeat",
    "late",
    "finish0",
    "finish1",
    "finish2",
    "finish3",
)


def wave(row):
    """The last-finishing task defines a non-overlapping decomposition."""
    jobs = [row[i : i + 4] for i in range(4, 20, 4)]
    starts = [job[1] for job in jobs]
    lag = [begin - send for send, begin, _, _ in jobs]
    send, begin, end, worker = max(jobs, key=lambda job: job[2])
    return (
        1,
        send,
        begin - send,
        end - begin,
        row[3] - end,
        row[3],
        row[2],
        max(starts) - min(starts),
        sum(lag),
        sum(j[2] - j[1] for j in jobs),
        max(lag),
        int(len(set(j[3] for j in jobs)) < 4),
        int(begin == max(starts)),
        *(int(worker == i) for i in range(4)),
    )


def reduce_groups(groups, expected):
    require(len(groups) == len(expected), "dispatch length")
    parts = {}
    for row, (name, _, _) in zip(groups, expected):
        counts = parts.setdefault(name, [0] * len(COLUMNS))
        for i, v in enumerate(wave(row)):
            counts[i] += v
    return parts


def validate_paths(records, arm, cell, ns):
    require(len(records) == len(ns) == 7, "missing paths")
    for step, parts in enumerate(records):
        counts = Counter(k for k, _, _ in observe.shapes(arm, cell, step))
        require(parts.keys() == counts.keys(), "wrong phases")
        span = 0
        for name, values in parts.items():
            require(
                len(values) == len(COLUMNS) and all(type(v) is int and v >= 0 for v in values),
                "invalid counters",
            )
            v = dict(zip(COLUMNS, values))
            require(v["groups"] == counts[name] == sum(values[-4:]), "wrong group totals")
            require(v["span"] == sum(v[k] for k in PATH) and v["body"] > 0, "critical path drift")
            require(
                max(v["spread"], v["enqueue"], v["max_lag"]) <= v["span"]
                and v["entry"] <= v["max_lag"] <= v["lag"] <= 4 * v["max_lag"]
                and v["body"] <= v["work"] <= 4 * v["span"]
                and max(v["repeat"], v["late"]) <= v["groups"],
                "invalid overlap",
            )
            span += v["span"]
        require(span <= ns[step], "overlapping spans")


def validate_gaps(row):
    steps = row["gaps"]
    require(len(steps) == 7, "wrong step count")
    for parts, gaps, wall in zip(row["path"], steps, row["sample"]["ns"]):
        require(
            parts.keys() == gaps.keys() and all(type(v) is int and v >= 0 for v in gaps.values()),
            "invalid gap",
        )
        require(
            sum(gaps.values()) + sum(part[COLUMNS.index("span")] for part in parts.values()) <= wall,
            "gaps exceed measured wall time",
        )


def compact(row, mode="G"):
    if row["event"] == "sample":
        cell, arm = row["cell"], row["arm"]
        s = row["sample"]
        observe.verify(mode, arm, cell, s, observe.ref.fixture(cell)[1])
        waves = s.pop("Waves")
        row["path"] = [reduce_groups(w, observe.shapes(arm, cell, k)) for k, w in enumerate(waves)]
        validate_paths(row["path"], arm, cell, s["ns"])
        if mode == "X":
            row["gaps"] = []
            for step, values in enumerate(s.pop("Gaps")):
                gaps = Counter()
                for (phase, _, _), value in zip(observe.shapes(arm, cell, step), values):
                    gaps[phase] += value
                row["gaps"].append(dict(gaps))
            validate_gaps(row)
    return row


def save(folder, target, mode):
    target.mkdir()
    shutil.copyfile(folder / "settle.jsonl", target / "settle.jsonl")
    journal = folder / "journal.jsonl"
    with (
        journal.open() as source,
        (target / "journal.jsonl.gz").open("xb") as file,
        gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as compressed,
    ):
        for line in source:
            if mode in observe.stage.PROBES:
                line = json.dumps(compact(json.loads(line), mode), separators=(",", ":")) + "\n"
            compressed.write(line.encode())
    if mode in ("Z", "F") or mode in observe.stage.TRACES:
        with (
            gzip.open(folder / "events.jsonl.gz", "rb") as events,
            lzma.open(target / "events.jsonl.xz", "xb", preset=5) as output,
        ):
            shutil.copyfileobj(events, output)
    if mode in observe.stage.SELECTORS:
        shutil.copyfile(folder / (mode + ".json"), target / (mode + ".json"))
    hashes = {p.name: probe.sha(p) for p in sorted(target.iterdir())}
    hashes["original_journal"] = probe.sha(journal)
    (target / "hashes.json").write_text(json.dumps(hashes, indent=2) + "\n")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for key in sys.argv[2:]:
        save(root / ("reference-" + key if key in ("Z", "F") else key), HERE / key, key)
