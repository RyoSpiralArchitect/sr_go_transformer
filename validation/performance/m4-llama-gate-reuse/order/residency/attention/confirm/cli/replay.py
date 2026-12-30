# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Validate the complete CLI sequences and report cold elapsed ratios separately."""

from pathlib import Path
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from order.residency.attention.confirm.cli import generate, prepare
from order.residency import score as parent
from order.panel import require, probe, load

HERE = generate.HERE


def read(rows, batch, *, restart=True):
    records = list(rows)
    require(
        records and records[0]["batch"] == batch and records[0]["config"] == probe.sha(HERE / "config.json"),
        "wrong invocation",
    )
    reader = parent.GuardedJournal(records)
    observations = {}
    signature = None
    for arm in generate.ORDERS[batch - 1]:
        if restart:
            window = []
            while not generate.recovered(window):
                window.append(reader.take("recovery", arm=arm))
            require(window[-1]["offset"] - window[0]["offset"] < 600_000_000_000, "recovery timeout")
        start = reader.take("start", arm=arm)
        if restart:
            require(start["memory"]["free_percent"] >= 50, "lost CLI headroom")
        # Each arm occurs once per pair. Require every in-flight observation
        # for that process to appear between its start and exit.
        running = sum(r["event"] == "running" and r["arm"] == arm for r in records)
        for _ in range(running):
            reader.take("running", arm=arm)
        end = reader.take("exit", arm=arm)
        usage = end["usage"]
        require(
            type(usage["ns"]) is int and 0 < usage["ns"] <= end["offset"] - start["offset"],
            "impossible elapsed time",
        )
        require(
            running > 0
            and usage["exit"] == 0
            and usage["peak_rss_bytes"] > 0
            and usage["user_s"] > 0
            and min(usage["major_faults"], usage["block_inputs"], usage["system_s"]) >= 0,
            "incomplete CLI",
        )
        r = reader.take("completion", arm=arm, prompt=1024)
        require(
            2 <= r["completion"] <= 64
            and (r["finish"] == "eos" or (r["finish"] == "length" and r["completion"] == 64)),
            "completion size",
        )
        require(all(re.fullmatch(r"[a-f0-9]{64}", r[k]) for k in ("raw", "text", "ids")), "invalid digest")
        sig = {k: r[k] for k in ("raw", "ids", "text", "prompt", "completion", "finish")}
        require(sig["raw"] == generate.initial_response(), "first response drift")
        if signature is not None:
            require(sig == signature, "CLI output drift")
        signature = sig
        observations[arm] = usage
    reader.take("after")
    env = reader.finish()
    require(env["initial_swapouts"] == env["final_swapouts"], "swap drift")
    return dict(
        order=generate.ORDERS[batch - 1],
        runs=observations,
        signature=signature,
        environment=env,
        ratio=observations["F"]["ns"] / observations["M"]["ns"],
    )


def interrupted():
    folder = HERE / "interrupted"
    generate.collect.stable(folder)
    rows = [json.loads(line) for line in (folder / "journal.jsonl").read_text().splitlines()]
    end = rows[-1]
    require(
        rows[0]["initial"]["swapouts"] == 69776
        and end["event"] == "running"
        and end["arm"] == "F"
        and end["memory"] == dict(free_percent=35, swapouts=71556),
        "different cold process failure",
    )
    try:
        read(rows, 1, restart=False)
    except ValueError as exc:
        require(str(exc) == "memory guard", "unmatched stop")
    else:
        raise ValueError("missing stop")
    return {name: probe.sha(folder / name) for name in ("settle.jsonl", "journal.jsonl")}


def expired(rows):
    require(len(rows) == 121 and rows[0]["batch"] == 1, "wrong restart")
    require(rows[0]["config"] == probe.sha(HERE / "config.json"), "CLI changed")
    reader = parent.GuardedJournal(rows)
    window = []
    for _ in range(120):
        window.append(reader.take("recovery", arm="M"))
        require(not generate.recovered(window), "restart was ready")
    require(595_000_000_000 <= reader.last < 600_000_000_000, "wrong preflight duration")
    environment = reader.finish()
    return dict(
        readings=len(window),
        last_ns=reader.last,
        peak_free=max(r["memory"]["free_percent"] for r in window),
        environment=environment,
    )


def score(root=HERE):
    builds = prepare.run.manifests()
    config = load(HERE, "config.json")
    require(
        config["flags"] == prepare.FLAGS
        and config["prompt_tokens"] == 1024
        and config["corpus_sha256"] == probe.sha(prepare.prior.CORPUS),
        "CLI input",
    )
    for a, v in builds.items():
        require(config["builds"][a]["runtime"] == v["diagnostic"]["runtime"], "unmatched runtime")
    require(config["builds"]["M"]["binary"] != config["builds"]["F"]["binary"], "duplicate CLI")
    pairs = []
    archive = root == HERE
    names = ("expired",) if archive else ("1", "2")
    timeout = None
    for name in names:
        folder = root / name
        generate.collect.stable(folder)
        with (folder / "journal.jsonl").open() as f:
            if archive:
                timeout = expired(list(map(json.loads, f)))
            else:
                pairs.append(read(map(json.loads, f), int(name)))
    if not archive:
        require(pairs[0]["signature"] == pairs[1]["signature"], "CLI output changed across passes")
    return dict(
        pairs=pairs,
        interrupted=interrupted(),
        recovery_timeout=timeout,
        inputs={
            f"{n}/{p}": probe.sha(root / n / p) for n in names for p in ("journal.jsonl", "settle.jsonl")
        },
        sources={
            p: probe.sha(HERE / p)
            for p in (
                "prepare.py",
                "generate.py",
                "protocol.md",
                "restart.md",
                "config.json",
                "replay.py",
                "../direct.py",
                "../run.py",
                "../../../score.py",
            )
        },
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE), indent=2))
