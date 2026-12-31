# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the boundary grid, the M4 mixed cap trial and two held Q4 screens."""
from collections import defaultdict
import gzip
from itertools import product
import json
from statistics import median
import sys

import export_probes as probes
from export_probes import HERE, require
import projection

sys.path.insert(0, str(HERE.parent / "llama-partial-admission"))
import admission

audit = admission.audit
policy = admission.check


def boundary(data):
    saved, reference = set(), {}
    for arm in "DP":
        for row in data["boundary-" + arm]:
            h, cap, workers, reverse = (row[k] for k in ("h", "mixed", "w", "reverse"))
            key = arm, h, cap, workers, reverse
            require(row["arm"] == arm and key not in saved, "duplicate boundary")
            saved.add(key)
            require(policy.digest(row["out"]) and
                    reference.setdefault((h, reverse), row["out"]) == row["out"], "toy output")
            copy = h if arm == "P" or h == 16 else 0
            remaining = 16 - copy
            wait = min(8, (remaining + cap - 1) // cap)
            widths = [16, 32, 32, 32]
            for _ in range(7):
                take = min(remaining, cap)
                widths.append(1 + (take or 1))
                remaining -= take
            if remaining:
                widths.append(remaining)
            widths.extend([1] * (11 + wait - len(widths)))
            require(row["input"] == 128 - copy and row["copied"] == copy and
                    row["ticks"] == 11 + wait and row["width"] == widths and
                    row["leader"] == list(range(4, 12)) and
                    row["follower"] == list(range(4 + wait, 12 + wait)) and
                    row["peak_pages"] == (6 if wait < 7 else 5), "boundary schedule")
    require(saved == set(product("DP", range(1, 17), (1, 2), (1, 4), (0, 1))),
            "boundary inventory")


def reference():
    prior, record = admission.load()
    admission.verify(prior, record, release=True)
    require(prior["revision"] == probes.RUNTIME, "different parent runtime")
    inputs = audit.read(admission.HERE / "inputs.json")
    seen, hashes = policy.reference(inputs)
    for arm in "DP":
        policy.check(prior["bits"][arm], arm, inputs, seen, hashes)
    return inputs, seen, hashes


def expected(case):
    order = case["Order"]
    chunks, shared, pages, peak, scratch, mixed = policy.expected("P", order)
    if case["Arm"] == "P":
        if "H" in order:
            chunks = chunks[:4] + [[1, 2]] * 4 + [[1, 1]] * 3 + [[1, 0]] * 4
            pages, mixed = 6, 0
        if "C" in order:
            chunks = chunks[:4] + [[1, 2]] * 7 + [[1, 0]] * 8
            mixed = 0
    return chunks, shared, pages, peak, scratch, mixed


def check_row(row, case, bits, inputs, seen, hashes):
    order, arm = case["Order"], case["Arm"]
    require(row["Case"] == case and row["Cap"] == (1 if arm == "D" else 2), "cap schedule")
    chunks, shared, pages, peak, scratch, mixed = expected(case)
    stats = row["Stats"]
    require(row["Chunks"] == chunks and stats["ticks"] == len(chunks) and
            stats["peak_tick_tokens"] == peak, "chunk boundaries")
    require(row["Mixed"] == mixed, "Q8 route")
    require(stats["coalesced_tokens"] == shared and
            stats["input_tokens"] == 64 * len(order) - shared and
            stats["generated_tokens"] == 8 * len(order), "input accounting")
    require(stats["kv_allocated_bytes"] == policy.va.PAGE * pages and
            stats["workspace_float_bytes"] == scratch, "storage")
    idle = ("active", "queue", "kv_reserved_bytes", "rejected", "canceled", "failed",
            "slow_consumers", "computing", "admission_used", "prefix_hits", "prefix_bytes",
            "prefix_tokens_reused")
    require(stats["completed"] == stats["submitted"] == stats["released"] == len(order)
            and stats["kernel_workers"] == 4 and all(stats[k] == 0 for k in idle), "release")
    require(("Probe" in row) == bits, "instrumentation")
    empty = dict(IDs="", Prompt="", Reason="", Text="", Times=None)
    if bits:
        empty["Probe"] = dict(End=0, KV="", Logits=None)
    for field, unused in empty.items():
        require(type(row[field]) is list and len(row[field]) == 2, "stream slots")
        if len(order) == 1:
            require(row[field][1] == unused, "unused second stream")
    for i, letter in enumerate(order):
        key = letter, 64, 8
        values = row["IDs"][i], row["Text"][i], row["Reason"][i], len(row["Times"][i])
        require(row["Prompt"][i] == inputs[letter + "64"]["ids"] and values == seen[key]
                and all(type(t) is int for t in row["Times"][i]), "actor output")
        if bits:
            require(row["Probe"][i] == hashes[key], "changed logits or KV")
    return policy.va.timing([row["Times"][0], row["Times"][len(order) - 1]])


def clients(run, name, inputs, seen, hashes):
    setup, *rows = run["rows"]
    require(setup["version"] == "go1.27.1" and setup["load"] > 0 and
            setup["prompt"] == inputs["A1024"]["ids"], "client setup")
    pairs, windows = defaultdict(dict), defaultdict(dict)
    for row, case in zip(rows, probes.plan(name), strict=True):
        values = check_row(row, case, name == "bits", inputs, seen, hashes)
        if name == "actor" and case["Group"] != "warm":
            key = 0, case["Group"], case["Round"], case["Order"]
            pairs[key][case["Arm"]] = values
            if case["Group"] == "eight":
                t = row["Times"][0]
                windows[case["Round"]][case["Arm"]] = (t[4] - t[0], t[7] - t[4])
    if name == "bits":
        return
    require(len(pairs) == 32, "pair count")
    changes = [[r["P"][k] / r["D"][k] for r in windows.values()] for k in (0, 1)]
    return score(pairs), [dict(ratio=median(g), wins=sum(v < 1 for v in g)) for g in changes]


def score(pairs):
    results = policy.summarize(pairs)
    require(set(results) == set(probes.GROUPS), "mixed cap groups")
    issues = []
    for group, values in results.items():
        limits = dict(lead=1.05, follow=1.05, lead_last=1.05, last=1.05, lead_gap=1.10, gap=1.10)
        if group == "eight":
            limits.update(follow=.97, last=1.)
            if values["follow"]["wins"] < 6:
                issues.append("eight/follower-wins")
        for key, limit in limits.items():
            require(values[key]["total"] == 8, "trial count")
            if values[key]["ratio"] > limit:
                issues.append(group + "/" + key)
    return dict(metrics=results, issues=sorted(issues), diagnostic=True)


def verify(data, record):
    require(set(data) == set(probes.NAMES), "incomplete study")
    boundary(data)
    for name in ("bits", "actor", "split", "wide"):
        audit.guard(data[name], "m4")
    audit.host_samples.verify(data, HERE, record["files"]["host-coverage.json"])
    ref = reference()
    clients(data["bits"], "bits", *ref)
    actor, windows = clients(data["actor"], "actor", *ref)
    gold = {}
    split = projection.score("split", data["split"], gold)
    wide = projection.score("wide", data["wide"], gold)
    require(record["results"] == dict(actor=actor, split=split, wide=wide), "changed results")
    require(record["status"] == "held" and actor["issues"]
            and not split["model_gate"] and not wide["model_gate"], "held screens only")
    return windows


def load():
    record = probes.load()
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, record


if __name__ == "__main__":
    require(sys.argv[1:] in ([], ["HEAD"]), "usage: screen.py [HEAD]")
    data, record = load()
    windows = verify(data, record)
    result = record["results"]
    print("Cap controls", result["actor"]["issues"])
    print("Eight shared IDs, first four and last three gaps", windows)
    for name in ("split", "wide"):
        arm = result[name]["choice"]
        metrics = result[name]["metrics"][arm]
        print(name, arm, "vs three rows", metrics["D"]["total"], "vs two", metrics["R"]["total"])
    print("Status", record["status"])
    require(sys.argv[1:] != ["HEAD"], "held diagnostics cannot authorize publication")
