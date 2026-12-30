# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A higher initial headroom requirement after the post-load swap stop."""
from pathlib import Path
import json
import sys
import time

if __package__:
    from . import collect
else:
    import collect


def ready(window):
    return len(window) == 13 and collect.settle.ready(window) and all(
        r["memory"]["free_percent"] >= 50 for r in window
    )


if __name__ == "__main__":
    start = time.monotonic_ns()
    rows = []
    with (Path(sys.argv[1]) / "settle.jsonl").open("x", buffering=1) as log:
        for i in range(120):
            row = dict(elapsed_ns=time.monotonic_ns()-start, **collect.settle.panel.host())
            print(json.dumps(row, separators=(",", ":")), file=log)
            rows.append(row)
            if ready(rows[-13:]):
                print("stable for 60 s with at least 50% free", flush=True)
                break
            time.sleep(5)
        else:
            raise SystemExit("insufficient headroom")
