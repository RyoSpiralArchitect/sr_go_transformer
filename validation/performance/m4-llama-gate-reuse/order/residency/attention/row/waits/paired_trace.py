# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""Reconcile both passes over the shared executable's Go test trace."""

import gzip
import json
from pathlib import Path
from statistics import median, mean
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import overlap, report, scheduler, shared
from order.panel import probe, require

CELLS = ("dual", "target")
ORDER = ("ZN", "NZ", "ZN", "NZ", "ZN")
STEPS = len(CELLS) * len(ORDER) * 7


def extract(folder, *, study=shared):
    """Decode twice. Match every plain wake with the independent overlap walk."""
    trace = folder / "runtime.trace"
    final = json.loads((folder / "journal.jsonl").read_text().splitlines()[-1])
    require(final["event"] == "after" and probe.sha(trace) == final["trace_sha256"], "wrong trace")
    require(probe.command("go", "version") == study.manifest(folder, "shared")["go"], "trace version")
    totals = []

    def parse(with_processors):
        with subprocess.Popen(
            ["go", "tool", "trace", "-d=parsed", trace], stdout=subprocess.PIPE, text=True
        ) as proc:
            try:
                events = scheduler.parse(proc.stdout, processors=with_processors)
                if with_processors:
                    events = overlap.integrate(events, totals)
                frames = scheduler.reduce_trace(events, 2 * STEPS)
                require(proc.wait() == 0, "trace decode")
                return frames
            finally:
                proc.stdout.close()

    frames = parse(False)
    require(parse(True) == frames and len(totals) == 2 * STEPS, "inconsistent reductions")
    header = dict(sha256=probe.sha(trace), columns=overlap.COLUMNS)
    with (
        (folder / "events.jsonl.gz").open("xb") as f,
        gzip.GzipFile(filename="", fileobj=f, mode="wb", mtime=0) as g,
    ):
        records = [dict(frame=frame, layer=times) for frame, times in zip(frames, totals)]
        for record in [header, *records]:
            g.write(json.dumps(record, separators=(",", ":")).encode() + b"\n")


def load_steps(folder, digest):
    with gzip.open(folder / "events.jsonl.gz", "rt") as f:
        header, *steps = map(json.loads, f)
    require(
        header == dict(sha256=digest, columns=list(overlap.COLUMNS))
        and report.sha(digest)
        and len(steps) == 2 * STEPS,
        "trace archive",
    )
    require(all(set(s) == {"frame", "layer"} for s in steps), "invalid step fields")
    return ((s["frame"], s["layer"]) for s in steps)


def worker_distribution(rows):
    """Keep process totals and per-forward concentration separate."""
    steps = []
    for row in rows:
        for frame in row["events"]:
            waited = [0] * 4
            for worker, ns, _, _ in frame["wake"]:
                waited[worker] += ns
            require(sum(waited) > 0, "missing worker delay")
            steps.append(waited)
    totals = [sum(v) for v in zip(*steps)]
    largest = [max(step) / sum(step) for step in steps]
    return dict(
        delay_ns=totals,
        share=[n / sum(totals) for n in totals],
        median_max_share=median(largest),
        worst_max_share=max(largest),
        most_affected=[sum(v[i] == max(v) for v in steps) for i in range(4)],
    )


def summary(rows, spans):
    """Compare equal numbers of steps without adding simultaneous intervals."""
    require(len(spans) == 28 and len(rows) == 4, "unbalanced samples")
    return dict(
        scheduler=report.scheduler(rows),
        workers=worker_distribution(rows),
        layer=dict(
            counts={k: sum(d[k] for d in spans) for k in overlap.COUNTS},
            mean_ns={k: mean(d[k] for d in spans) for k in overlap.TIMES},
            median_ns={k: median(d[k] for d in spans) for k in overlap.TIMES},
        ),
    )
