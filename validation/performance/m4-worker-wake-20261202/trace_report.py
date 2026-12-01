#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Count actual dispatch sends/replies and the Go goroutines those sends wake."""

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from score import score
from trial import HERE, SPEC, probe

LOG = re.compile(r'\bG=(\d+) Log .*Category="monolith\.dispatch" Message="([^"]+) (\d+) (\d+) (\d+)"')
WAKE = re.compile(r"\bG=(\d+) StateTransition .*GoID=(\d+) Waiting->Runnable")
FRAME = re.compile(r"^\t([^\t\n]+?) @ 0x[0-9a-f]+$", re.M)
PREFIX = "github.com/RyoSpiralArchitect/sr_go_tranformer/cmd/monolith.(*kernelExecutor)."


def read_trace(path, go):
    proc = subprocess.run([go, "tool", "trace", "-d=parsed", path], capture_output=True, check=True)
    # Parsed events begin at column zero. Stacks and source locations are indented.
    events = re.split(r"(?m)(?=^M=)", proc.stdout.decode())
    counts = defaultdict(Counter)
    worker_ids = set()
    owner_ids = set()
    pending = []
    for event in events:
        header = event.partition("\n")[0]
        wake = WAKE.search(header)
        if wake:
            frames = FRAME.findall(event)
            if not frames or frames[0] != "runtime.chansend1":
                continue
            sender, target = map(int, wake.groups())
            if any(f in (PREFIX + "parallel", PREFIX + "dispatch") for f in frames):
                pending.append(("worker_wakes", sender, target))
            elif PREFIX + "run" in frames:
                pending.append(("owner_wakes", target, sender))
            continue
        mark = LOG.search(header)
        if not mark:
            continue
        owner, role, tiles, sent, received = mark.groups()
        owner = int(owner)
        tiles = int(tiles)
        sent = int(sent)
        received = int(received)
        owner_ids.add(owner)
        wakes = Counter()
        for kind, observed_owner, worker in pending:
            if owner != observed_owner or owner == worker:
                raise ValueError("unattributable executor wake")
            wakes[kind] += 1
            worker_ids.add(worker)
        pending.clear()
        if sent != received or wakes["worker_wakes"] > sent or wakes["owner_wakes"] > received:
            raise ValueError("wake counts exceed completed work")
        counts[role, tiles].update(
            calls=1,
            submitted=sent,
            acknowledged=received,
            worker_wakes=wakes["worker_wakes"],
            owner_wakes=wakes["owner_wakes"],
        )
    if pending or len(owner_ids) != 1 or not 1 <= len(worker_ids) <= SPEC["workers"]:
        raise ValueError("incomplete executor trace")
    rows = [dict(role=role, tiles=tiles, **v) for (role, tiles), v in sorted(counts.items())]
    total = sum(counts.values(), Counter())
    return dict(
        measured_forwards=SPEC["steps"],
        observed_workers=len(worker_ids),
        totals=dict(total),
        projections=rows,
    )


def export(run, out, go):
    observation = score("llama32-3b", run / "events.jsonl", True)
    if not observation["passed"]:
        raise ValueError("trace run exceeded memory conditions")
    out.mkdir(exist_ok=False, parents=True)
    report = {}
    for key, digest in observation["traces"].items():
        src = run / (key + ".trace")
        if probe.sha(src) != digest:
            raise ValueError("raw trace identity differs")
        data = src.read_bytes()
        if any(s in data for s in (b"/Users/", b"/private/var/", b"/Volumes/")):
            raise ValueError("trace includes an absolute host path")
        dest = out / (key + ".trace.gz")
        dest.write_bytes(gzip.compress(data, mtime=0))
        report[key] = dict(raw_sha256=digest, packed_sha256=probe.sha(dest), **read_trace(src, go))
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


def verify(directory, go):
    report = json.loads((directory / "summary.json").read_bytes())
    with TemporaryDirectory() as temp:
        for key, entry in report.items():
            packed = directory / (key + ".trace.gz")
            data = gzip.decompress(packed.read_bytes())
            if (
                probe.sha(packed) != entry["packed_sha256"]
                or hashlib.sha256(data).hexdigest() != entry["raw_sha256"]
            ):
                raise ValueError("archived trace differs")
            path = Path(temp) / "replay.trace"
            path.write_bytes(data)
            parsed = read_trace(path, go)
            if any(entry[k] != v for k, v in parsed.items()):
                raise ValueError("wake attribution differs")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    ex = sub.add_parser("export")
    ex.add_argument("run", type=Path)
    ex.add_argument("output", type=Path)
    ve = sub.add_parser("verify")
    ve.add_argument("directory", type=Path)
    for s in (ex, ve):
        s.add_argument("--go", default="go")
    args = cli.parse_args()
    if args.action == "export":
        export(args.run, args.output, args.go)
    else:
        verify(args.directory, args.go)
