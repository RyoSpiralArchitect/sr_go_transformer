# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Wait for additional headroom after a pre-decode memory guard stop."""
import json
from pathlib import Path
import sys
import time

if __package__:
    from .notify import panel
else:
    from notify import panel
from crossover.panel import AC


def ready(window):
    if not window or window[-1]["elapsed_ns"] - window[0]["elapsed_ns"] < 60_000_000_000:
        return False
    return all(
        r["power"] == AC
        and r["low_power"] == 0
        and r["memory"]["free_percent"] >= 43
        and r["memory"]["swapouts"] == window[0]["memory"]["swapouts"]
        for r in window
    )


if __name__ == "__main__":
    start = time.monotonic_ns()
    rows = []
    with (Path(sys.argv[1]) / "settle.jsonl").open("x", buffering=1) as log:
        for i in range(120):
            row = dict(elapsed_ns=time.monotonic_ns() - start, **panel.host())
            print(json.dumps(row, separators=(",", ":")), file=log)
            rows.append(row)
            if ready(rows[-13:]):
                print("stable for 60 s", flush=True)
                break
            time.sleep(5)
        else:
            raise SystemExit("headroom not stable")
