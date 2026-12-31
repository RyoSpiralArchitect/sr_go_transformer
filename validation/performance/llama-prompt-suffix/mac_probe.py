# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Run one native, offline Go probe on macOS and preserve its host samples."""

import json
import os
import re
import shutil
import subprocess
import time

from stagger import require
import audit


def sample(folder):
    def read(*cmd):
        return subprocess.check_output(cmd, text=True)

    swap = next(line for line in read("/usr/bin/vm_stat").splitlines()
                if line.startswith("Swapouts:"))
    free = read("/usr/bin/memory_pressure", "-Q").split()[-1].rstrip("%")
    return dict(ac="AC Power" in read("/usr/bin/pmset", "-g", "batt"),
                available=int(free), load_one=os.getloadavg()[0],
                free_mib=shutil.disk_usage(folder).free >> 20,
                swapouts=int(swap.split()[-1].rstrip(".")))


def safe(row, swapouts, before=False):
    return (row["ac"] and row["free_mib"] >= 4096 and row["swapouts"] == swapouts
            and row["available"] >= (56 if before else 42)
            and (not before or row["load_one"] <= 10))


def collect(folder, executable, test, env):
    """Use a new folder per attempt. A guard failure never overwrites a run."""
    folder.mkdir()
    with (folder / "host.jsonl").open("x", buffering=1) as log:
        start = time.monotonic()

        def take(stage):
            row = sample(folder)
            print(json.dumps(dict(stage=stage, at=time.monotonic() - start, **row)), file=log)
            return row

        first = take("pre")
        require(safe(first, first["swapouts"], True), "host not ready")
        for _ in range(4):
            time.sleep(4)
            require(safe(take("pre"), first["swapouts"], True), "unstable preflight")
        require(safe(take("start"), first["swapouts"], True), "unsafe launch")
        cmd = [str(executable), "-test.v", "-test.run", "^" + test + "$"]
        with (folder / "output.log").open("xb") as out:
            proc = subprocess.Popen(cmd, cwd=executable.parent / "src", env=env,
                                    stdout=out, stderr=subprocess.STDOUT)
            try:
                while True:
                    require(safe(take("run"), first["swapouts"]), "host interruption")
                    try:
                        proc.wait(timeout=3)
                        break
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                take("end")
                print(json.dumps(dict(returncode=proc.returncode)), file=log)
    return read_run(folder, test)


def read_run(folder, test):
    events = [json.loads(line) for line in (folder / "host.jsonl").read_text().splitlines()]
    result = events.pop()
    require(result == {"returncode": 0} and len(events) >= 8, "missing exit or host samples")
    require([r["stage"] for r in events] ==
            ["pre"] * 5 + ["start"] + ["run"] * (len(events) - 7) + ["end"],
            "host sequence")
    require(all(4 <= b["at"] - a["at"] <= 5 for a, b in zip(events[:4], events[1:5]))
            and 0 <= events[5]["at"] - events[4]["at"] <= 1, "preflight duration")
    require(all(safe(r, events[0]["swapouts"], i <= 5) for i, r in enumerate(events)),
            "host limits")
    require(all(0 <= b["at"] - a["at"] <= 4 for a, b in zip(events[5:], events[6:])),
            "incomplete host coverage")
    lines = (folder / "output.log").read_text().splitlines()
    require(len(lines) >= 4 and lines[0].split() == ["===", "RUN", test]
            and lines[-1] == "PASS", "incomplete Go test")
    passed = re.fullmatch(r"--- PASS: " + re.escape(test) + r" \(([0-9]+\.[0-9]+)s\)", lines[-2])
    require(passed and 0 < float(passed[1]) <= events[-1]["at"] - events[5]["at"] + .005,
            "test duration")
    rows = [json.loads(line) for line in lines[1:-2]]
    require(audit.host_samples.minimum_ns(rows) <= (float(passed[1]) + .005) * 1e9,
            "short test clock")
    pre = [dict(step=i, ac=r["ac"], free=r["available"], space=r["free_mib"],
                load=r["load_one"], swapouts=r["swapouts"], at=r["at"])
           for i, r in enumerate(events[:5])]
    host = events[5:]
    for row in host[1:-1]:
        row["elapsed"] = row["at"] - host[1]["at"]
    run = dict(rows=rows, pre=pre, host=host)
    audit.guard(run, "m4")
    return run
