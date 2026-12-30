# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A/B replay of queueing four jobs or using the caller for the last range."""
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from order.panel import END, FILES, SIG, check, host, load, plan, probe, require, wait_for_memory, worker

RUNS = ("G1", "T1", "T2", "G2")
PAIRS = "QA AQ AQ QA QQ AQ QA QA AQ AA QA AQ AQ QA".split()


def schedule(tag):
    pos = 0 if tag[1] == "1" else 12
    for i, arms in enumerate(["QA"] + PAIRS):
        if tag[1] == "2":
            arms = arms[::-1]
        kind = "warm" if i == 0 else "control" if arms[0] == arms[1] else "mixed"
        key = pos if tag[0] == "G" and kind == "mixed" else "I"
        for arm in arms:
            yield kind, i, arm, key
        if kind == "mixed":
            pos += 1


def validate(mode, arm, key, s):
    require(
        s["signature"] == SIG and len(s["ns"]) == 7 and all(type(n) is int and n > 0 for n in s["ns"]),
        "signature or time",
    )
    if mode == "T":
        require("Trace" not in s and "Joined" not in s, "observer leak")
        return
    require(len(s["Trace"]) == len(s["Joined"]) == 7, "trace length")
    for ns, orders, trace, joined in zip(s["ns"], plan(key), s["Trace"], s["Joined"]):
        require(len(trace) == len(joined) == 28 and sum(joined) <= ns, "gate accounting")
        for order, layer, span in zip(orders, trace, joined):
            require(tuple(j[0] for j in layer) == order, "range drift")
            for pos, (_, wid, cpu, wall, end) in enumerate(layer):
                caller = arm == "A" and pos == 3
                require(
                    all(type(v) is int for v in (wid, cpu, wall, end, span))
                    and (wid == 4 if caller else 0 <= wid < 4)
                    and cpu == 0
                    and 0 < wall <= end <= span,
                    "worker or duration drift",
                )


def request(arm, key):
    return dict(orders=plan(key), caller=arm == "A")


def run(folder, model, *, home=HERE, sequence=schedule, verify=validate, fields=request):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / name) == sha for name, sha in FILES.items()), "model drift")
    power = load(HERE.parent, "result.json")["environment"]["power"]
    initial = wait_for_memory()
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **kw):
            nonlocal initial
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **kw)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            if event == "ready":
                require(row["memory"]["swapouts"] >= initial["swapouts"], "counter reversal")
                initial = row["memory"]
            check(row, initial, power)
            return row["offset"]

        def stable(t, duration, tag):
            while True:
                time.sleep(2)
                if save("stable", run=tag) - t >= duration * 1_000_000_000:
                    return

        stable(save("before", initial=initial), 30, None)
        for tag in RUNS:
            mode = tag[0]
            print("loading", tag, flush=True)
            require(load(folder, mode + ".json") == load(home, mode + ".json"), "manifest drift")
            save("load", run=tag)
            with worker(folder, model, mode, tag) as child:
                loaded = child.request("load", sessions=1, prefix=1024, ids=SIG["ids"])
                require(loaded == dict(endpoint=END["endpoint"], file_sha256=END["file_sha256"]), "KV drift")
                stable(save("ready", run=tag, loaded=loaded), 10, tag)
                for kind, i, arm, key in sequence(tag):
                    s = child.request("decode", **fields(arm, key))
                    save("sample", run=tag, kind=kind, pair=i, arm=arm, key=key, sample=s)
                    verify(mode, arm, key, s)
                parent = child.request("verify")
                require(parent == END["endpoint"], "changed parent")
            save("after", run=tag, parent=parent)
            print("complete", tag, flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
