# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check the retained host log against relative times recovered from the original sampler."""
from hashlib import sha256
import json
import re

from stagger import require


def minimum_ns(rows):
    # Observations run serially. Only the two clients inside one observation
    # overlap. Ignore initialization or hashing time not explicitly recorded.
    elapsed = 0
    for row in rows:
        elapsed += row.get("load_ns", 0) + row.get("load", 0)
        if "streams" in row:
            elapsed += max(stream["end"] for stream in row["streams"])
        if "Times" in row:
            elapsed += max(times[-1] for times in row["Times"] if times)
        if "ns" in row:
            ns = row["ns"]
            elapsed += sum(ns) if isinstance(ns, list) else ns
    return elapsed


def verify_run(run, clock, interrupted=False):
    host, rows = run["host"], run["rows"]
    seconds = clock["seconds"]
    expected = sha256(json.dumps(host, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(len(seconds) == len(host) and clock["samples_sha256"] == expected,
            "missing or changed host sample")
    intel = "stage" in host[0]
    start = 5 if intel else 0
    require(all(type(s) is int for s in seconds) and seconds[start] == 0,
            "host time origin")
    # Wall timestamps are in whole seconds. A three-second sample can
    # straddle four seconds. One rejected server launch includes a
    # 5.32 s sampling stall while it was loading, before any requests.
    for a, b in zip(seconds, seconds[1:]):
        limit = 6 if interrupted else 4
        require(0 <= b - a <= limit, "gap in host observations")
    if intel:
        require(all(1 <= b - a <= 3 for a, b in zip(seconds[:5], seconds[1:6])),
                "Intel readiness intervals")
    else:
        # elapsed is the monotonic time before a sample. The UTC field
        # records whole seconds after it. Check adjacent intervals as well
        # as the full trace. Preserve any larger absolute offsets explicitly
        # in the pinned receipt, indexed from the first running sample.
        offsets = [100 * s - round(100 * row["elapsed"])
                   for s, row in zip(seconds[1:-1], host[1:-1])]
        outside = [[i, v] for i, v in enumerate(offsets, 1) if abs(v) > 110]
        require(outside == clock.get("wall_offsets_cs", []) and
                all(abs(b - a) <= 110 for a, b in zip(offsets, offsets[1:])),
                "host clock mismatch")
    # The two rounded endpoints can understate actual duration by <1 s.
    covered = seconds[-1] + 1
    require(covered * 1_000_000_000 >= minimum_ns(rows), "host trace ended early")
    if interrupted:
        require(clock.get("interrupted") is True and "test_pass" not in clock,
                "missing interruption")
    elif rows[-1].get("complete") is True:
        require([r.get("code") for r in rows[-3:-1]] == [0, 0], "server exit")
    else:
        match = re.fullmatch(r"--- PASS: Test\w+ \(([0-9]+\.[0-9]+)s\)", clock.get("test_pass", ""))
        require(match and 0 < float(match[1]) <= covered + .005 and
                minimum_ns(rows) <= (float(match[1]) + .005) * 1e9, "probe result or duration")
    require("returncode" not in clock or clock["returncode"] == 0, "wrapper exit")


def inventory(data, path=()):
    if isinstance(data, dict):
        if "host" in data and "rows" in data:
            yield "/".join(path), data
        else:
            for name, value in data.items():
                yield from inventory(value, (*path, name))
    elif isinstance(data, list):
        for i, value in enumerate(data):
            yield from inventory(value, (*path, str(i)))


def verify(data, here, digest):
    raw = (here / "host-coverage.json").read_bytes()
    require(sha256(raw).hexdigest() == digest, "changed host coverage")
    clocks = json.loads(raw)
    runs = dict(inventory(data))
    require(runs.keys() == clocks.keys(), "host coverage inventory")
    for path, run in runs.items():
        verify_run(run, clocks[path], path.startswith("stopped/"))
