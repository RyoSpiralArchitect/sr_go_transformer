# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Bound the optional private-heap preflight to ten minutes."""

import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from order.residency import restart
from order.panel import host


def ready(window):
    return restart.ready(window) and min(r["memory"]["free_percent"] for r in window) >= 60


def check(folder):
    samples = []
    start = time.monotonic_ns()
    with (folder / "settle.jsonl").open("x", buffering=1) as log:
        for i in range(120):
            row = dict(elapsed_ns=time.monotonic_ns() - start, **host())
            if row["elapsed_ns"] >= 600_000_000_000:
                break
            samples.append(row)
            print(json.dumps(row, separators=(",", ":")), file=log)
            if ready(samples[-13:]):
                print("stable at 60% or more for 60 s", flush=True)
                return True
            if i < 119:
                time.sleep(min(5, max(0, 600 - (time.monotonic_ns() - start) / 1e9)))
    return False


if __name__ == "__main__":
    if not check(Path(sys.argv[1]).resolve()):
        raise SystemExit("insufficient private heap headroom")
