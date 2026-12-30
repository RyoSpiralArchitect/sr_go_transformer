# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check one F completion against M's preserved response, without pairing times."""

import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from order.residency.attention.confirm.cli import generate, prepare
from order.residency import restart, score as parent
from order.panel import FILES, check, host, probe, load, require

HERE = generate.HERE
FIELDS = ("raw", "ids", "text", "prompt", "completion", "finish")


def expected():
    with (HERE / "interrupted/journal.jsonl").open() as f:
        m = next(r for r in map(json.loads, f) if r["event"] == "completion")
    require(m["arm"] == "M", "expected main")
    return {k: m[k] for k in FIELDS}


def wait(folder):
    samples = []
    start = time.monotonic_ns()
    with (folder / "settle.jsonl").open("x", buffering=1) as stream:
        while time.monotonic_ns() - start < 1_800_000_000_000:
            row = dict(elapsed_ns=time.monotonic_ns() - start, **host())
            print(json.dumps(row, separators=(",", ":")), file=stream)
            require(row["power"] == generate.collect.settle.AC and row["low_power"] == 0, "power drift")
            samples.append(row)
            if restart.ready(samples[-13:]):
                return row["memory"]
            time.sleep(5)
    raise ValueError("insufficient headroom for parity check")


def run(root, model, reference):
    folder = root / "parity"
    folder.mkdir(mode=0o700)
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / n) == h for n, h in FILES.items()), "model drift")
    config = load(HERE, "config.json")
    require(config == load(root, "config.json") and config["flags"] == prepare.FLAGS, "invocation drift")
    require(probe.sha(root / "prompt.txt") == config["prompt_sha256"], "prompt drift")
    require(probe.sha(root / "F") == config["builds"]["F"]["binary"], "candidate drift")
    baseline = reference.read_bytes()
    require(generate.output(baseline) == expected(), "main response drift")
    initial = wait(folder)
    start = time.monotonic_ns()
    with (folder / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, generate.collect.settle.AC)
            return row

        ready = save("before", initial=initial, config=probe.sha(HERE / "config.json"))
        require(ready["memory"]["free_percent"] >= 50, "lost headroom")
        print("checking F against the original M response", flush=True)
        status = generate.invoke(folder, model, "F", save, probe.isolated_go_environment())
        save("exit", code=status["exit"])
        require(status["exit"] == 0, "candidate failed")
        actual = (folder / "F.output").read_bytes()
        save("completion", arm="F", equal=actual == baseline, **generate.output(actual))
        require(actual == baseline, "response mismatch")
        save("after")


def verify(folder, *, allow_stop=False):
    generate.collect.stable(folder)
    settle = [json.loads(v) for v in (folder / "settle.jsonl").read_text().splitlines()]
    require(restart.ready(settle[-13:]) and settle[-1]["elapsed_ns"] < 1_800_000_000_000, "preflight")
    rows = [json.loads(v) for v in (folder / "journal.jsonl").read_text().splitlines()]
    reader = parent.GuardedJournal(rows)
    require(
        reader.initial == settle[-1]["memory"] and rows[0]["memory"]["free_percent"] >= 50, "load pressure"
    )
    require(rows[0]["config"] == probe.sha(HERE / "config.json"), "run settings")
    require(len(rows) > 4, "missing power checks")
    files = dict(
        records={n: probe.sha(folder / n) for n in ("journal.jsonl", "settle.jsonl")},
        sources={n: probe.sha(HERE / n) for n in ("parity.py", "parity.md", "generate.py", "config.json")},
    )
    if allow_stop and rows[-1]["event"] == "running":
        for _ in rows[1:-1]:
            reader.take("running", arm="F")
        require(
            reader.initial["swapouts"] == 71556
            and rows[-1]["memory"] == dict(free_percent=34, swapouts=85512),
            "unexpected guard",
        )
        try:
            reader.take("running", arm="F")
        except ValueError as exc:
            require(str(exc) == "memory guard" and not list(reader.stream), "unexpected stop")
        else:
            raise ValueError("unobserved memory stop")
        return dict(signature=None, initial=reader.initial, stopped=rows[-1], **files)
    for _ in range(len(rows) - 4):
        reader.take("running", arm="F")
    reader.take("exit", code=0)
    reader.take("completion", arm="F", equal=True, **expected())
    reader.take("after")
    return dict(signature=expected(), environment=reader.finish(), **files)


if __name__ == "__main__":
    if len(sys.argv) == 4:
        run(*(Path(s).resolve() for s in sys.argv[1:]))
    elif len(sys.argv) in (1, 2):
        folder = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else HERE / "parity"
        print(json.dumps(verify(folder, allow_stop=len(sys.argv) == 1), indent=2))
    else:
        raise SystemExit("use parity.py [RECEIPTS] or parity.py BUILD_DIR SNAPSHOT ORIGINAL_MAIN_OUTPUT")
