# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare independent Llama binaries with identical immutable cache snapshots."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import time

from resident import BASE, CELLS, FILES, HERE, PREVIOUS, phase, prior, probe, require, worker

TARGET = (1, 1024)
ORDERS = ("AB", "BA", "AA", "BA", "AB", "BB", "BA", "AB", "AB", "BA")
CONTROLS = ("BA", "AB", "AB", "BA")


def reference(sessions, prefix):
    path = PREVIOUS / "llama" / f"s{sessions}.jsonl"
    records = map(json.loads, path.read_bytes().splitlines())
    return next(row for row in records if row["event"] == "measurement" and row["prefix"] == prefix)


def load(folder, name):
    return json.loads((folder / name).read_bytes())


def wait_for_memory():
    # Wait outside the schedule. Once timing begins, any swap-out invalidates the run.
    last = probe.memory()
    for _ in range(60):
        time.sleep(5)
        current = probe.memory()
        if current["swapouts"] == last["swapouts"] and min(
            last["free_percent"], current["free_percent"]
        ) >= phase.fixed.MIN_FREE_PERCENT:
            return current
        last = current
    raise RuntimeError("insufficient memory headroom before measurement")


def collect(folder, model):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "expected M4")
    require(all(probe.sha(model / name) == digest for name, digest in FILES.items()), "wrong model")
    wait_for_memory()  # Avoid adding two residents during active swap.
    with ExitStack() as stack:
        residents = {arm: stack.enter_context(worker(folder, model, arm, "measure-" + arm)) for arm in "AB"}
        initial = wait_for_memory()
        prior.save(folder / "initial.json", initial)
        journal = stack.enter_context((folder / "journal.jsonl").open("x", buffering=1))
        for sessions, prefix in CELLS:
            ref = reference(sessions, prefix)
            ids = list(zip(*ref["decode"]["token_ids"]))
            export = load(folder, f"export-{sessions}-{prefix}.json")
            require(ref["prompt_sha256"] == export["prepare"]["prompt_sha256"], "prompt drift")
            for child in residents.values():
                loaded = child.request("load", sessions=sessions, prefix=prefix, ids=ids)
                require(loaded == dict(endpoint=export["endpoint"], file_sha256=export["file_sha256"]), "wrong KV")
            orders = ORDERS if (sessions, prefix) == TARGET else CONTROLS
            for pair, order in enumerate(("AB", *orders)):
                for arm in order:
                    sample = residents[arm].request("decode")
                    memory = probe.memory()
                    row = dict(sessions=sessions, prefix=prefix, pair=pair, arm=arm, sample=sample, memory=memory)
                    print(json.dumps(row, separators=(",", ":")), file=journal)
                    phase.fixed.check_memory(memory, initial)
                print(sessions, prefix, pair, order, flush=True)
            for child in residents.values():
                require(child.request("verify") == export["endpoint"], "changed parent")


def score(folder):
    candidate = (HERE / "candidate.txt").read_text().strip()
    a, b = load(folder, "A.json"), load(folder, "B.json")
    require(a["revision"] == BASE and b["revision"] == candidate and a["fixture_files"] == b["fixture_files"]
            and a["binary_sha256"] != b["binary_sha256"], "wrong builds")
    require(a["go"] == b["go"] == prior.VERSION and
            a["fixture_sha256"] == b["fixture_sha256"] == phase.fixed.fixture_sha(), "wrong fixture")
    initial = load(folder, "initial.json")
    phase.fixed.check_memory(initial, initial)
    journal = folder / "journal.jsonl"
    records = iter(map(json.loads, journal.read_bytes().splitlines()))
    results = {}
    for sessions, prefix in CELLS:
        target = (sessions, prefix) == TARGET
        orders = ORDERS if target else CONTROLS
        ref = reference(sessions, prefix)
        export = load(folder, f"export-{sessions}-{prefix}.json")
        require(ref["prompt_sha256"] == export["prepare"]["prompt_sha256"], "prompt drift")
        endpoint, prep = export["endpoint"], export["prepare"]
        require((prep["sessions"], prep["prefix"]) == (sessions, prefix)
                and prep["positions"] == endpoint["positions"] == [prefix] * sessions
                and prep["kv_sha256"] == endpoint["kv_sha256"]
                and prep["first_logits_sha256"] == endpoint["first_logits_sha256"]
                and endpoint["ids"] == [ids[0] for ids in ref["decode"]["token_ids"]], "wrong endpoint")
        expected = ref["decode"]
        signature = None
        ratios = {"AB": [], "BA": []}
        controls = {}
        for pair, order in enumerate(("AB", *orders)):
            times = []
            for arm in order:
                row = next(records)
                require([row[k] for k in ("sessions", "prefix", "pair", "arm")] ==
                        [sessions, prefix, pair, arm], "schedule mismatch")
                phase.fixed.check_memory(row["memory"], initial)
                sample = row["sample"]
                sig = sample["signature"]
                if signature is None:
                    signature = sig
                require(sig == signature and len(sig["logits"]) == 8 and
                        sig["logits"][0] == export["endpoint"]["first_logits_sha256"] and
                        sig["ids"] == [list(x) for x in zip(*expected["token_ids"])] and
                        sig["positions"] == [prefix + 7]*sessions and sig["kv_sha256"] == expected["kv_sha256"]
                        and sig["kv_bytes"] == expected["kv_payload_bytes"], "output mismatch")
                require(len(sample["ns"]) == 7 and all(type(n) is int and n > 0 for n in sample["ns"]), "times")
                times.append(sum(sample["ns"]))
            if pair:
                if order in ratios:
                    ratios[order].append(Fraction(times[order.index("B")], times[order.index("A")]))
                else:
                    controls[order] = float(Fraction(times[1], times[0]))
        mixed = ratios["AB"] + ratios["BA"]
        middle = median(mixed)
        wins = sum(x < 1 for x in mixed)
        by_order = {k: median(v) for k, v in ratios.items()}
        passed = middle <= Fraction(105, 100)
        if target:
            passed = middle <= Fraction(98, 100) and wins >= 6 and max(by_order.values()) < 1
        results[f"{prefix}x{sessions}"] = dict(median_ratio=float(middle), wins=wins, pairs=len(mixed),
                by_order={k: float(v) for k, v in by_order.items()}, same_arm=controls, passed=passed)
    sentinel = object()
    require(next(records, sentinel) is sentinel, "trailing sample")
    return dict(cells=results, exact=True, passed=all(x["passed"] for x in results.values()),
                journal_sha256=probe.sha(journal))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    if args.model:
        collect(args.folder.resolve(), args.model.resolve())
    print(json.dumps(score(args.folder), indent=2))
