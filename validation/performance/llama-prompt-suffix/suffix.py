# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the three independent prompt-suffix checks and the conditional HTTP test."""

from collections import defaultdict
import gzip
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

import stage_suffix as stage
import placebo
import audit as prefill
from stagger import require
import verify_actor as va
from verify_http import screen, summarize

HERE = Path(__file__).resolve().parent
FILES = ("protocol.txt", "suffix-design.json", "suffix-protocol.txt", "suffix_test.go.txt",
         "candidate.patch.gz", "stage_suffix.py", "measurements.json.gz",
         "placebo-protocol.txt", "placebo.py")
PROBES = {
    "bits": "49f45e27d6cae83d3ad36cabbcd81604ed5d101fb8456241fb9b887e8b53bab4",
    "actor": "08ae37978dde63a74ffb29debb36afe8a0952d91f895b013e59f9fa51d73d82f",
    "suffix": "f0c3ce40d0c156b3a5483e72d7d867fda55202b6ff9aa7a668b54216915a04c5",
}
SERVER = "018afe5f2d8bf62eb795d038dc2f1ac97800c585673aa89ee1508de605914204"


def previous():
    data, record = prefill.load()
    prefill.verify(data, record)
    require(record["files"]["measurements.json.gz"] ==
            "b054afb3be865c1698183dc9bde09dfac39514b9bc2734a03b226197ebb47b23",
            "different in-flight study")
    return data


def terminal(row, n, together):
    if n == 64:
        chunks = [[16, 16 if together else 0]] + [[16, 16]] * 2 + [[15, 15]]
        pages, peak, scratch = 6, 16, 2993664
    else:
        chunks = [[64, 0]] + [[32, 32]] * 29 + [[31, 31]]
        pages, peak, scratch = 66, 64, 8907264
    chunks.extend([[1, 1]] * 8)
    stats = row["Stats"]
    idle = ("active", "queue", "kv_reserved_bytes", "rejected", "canceled", "failed",
            "slow_consumers", "computing", "admission_used", "prefix_hits", "prefix_bytes",
            "prefix_tokens_reused")
    require(row["Chunks"] == chunks and stats["ticks"] == len(chunks) and
            stats["peak_tick_tokens"] == peak, "terminal tick shape")
    require(all(stats[k] == 0 for k in idle) and stats["kernel_workers"] == 4 and
            stats["completed"] == stats["submitted"] == stats["released"] == 2 and
            stats["generated_tokens"] == 16 and stats["input_tokens"] == n + 1 and
            stats["coalesced_tokens"] == n - 1, "terminal counters")
    require(stats["kv_allocated_bytes"] == pages * va.PAGE and
            stats["workspace_float_bytes"] == scratch, "terminal storage")


def check_actor(run, mode, inputs, seen, hashes):
    prefill.guard(run, "m4")
    setup, *rows = run["rows"]
    plan = stage.scenarios(mode)
    require(setup["version"] == "go1.27.1" and setup["prompt"] == inputs["A1024"]["ids"]
            and setup["load"] > 0 and len(rows) == len(plan), "actor inventory")
    pairs = defaultdict(dict)
    for row, case in zip(rows, plan):
        require(row["Case"] == case, "actor order")
        n, arm, order = case["Length"], case["Arm"], case["Order"]
        match, together = "C" not in order, case["Delay"] == 0
        if arm == "T" and match:
            terminal(row, n, together)
        else:
            va.check_ticks(row, n, match, together)
        for k in ("Prompt", "IDs", "Text", "Reason", "Times"):
            require(len(row[k]) == 2, "actor record width")
        for i, letter in enumerate(order):
            key = letter, n, 8
            result = row["IDs"][i], row["Text"][i], row["Reason"][i], len(row["Times"][i])
            require(row["Prompt"][i] == inputs[letter + str(n)]["ids"]
                    and result == seen[key], "changed actor completion")
            if mode == "bits":
                require(len(row["Probe"]) == 2 and row["Probe"][i] == hashes[key],
                        "logits, KV or position changed")
        if mode == "actor":
            require("Probe" not in row, "instrumented timing")
        values = va.timing(row["Times"])
        if mode == "actor" and case["Group"] != "warm":
            k = 0, case["Group"], case["Round"], order
            pairs[k][{"P": "D", "T": "P"}[arm]] = values
    return summarize(pairs)


def actor(base, data):
    inputs = prefill.read(prefill.HERE / "inputs.json")
    seen, hashes = prefill.previous(base), {}
    for mode in ("D", "P"):
        va.check_run(base["actor"][mode], mode, inputs, seen, hashes)
    check_actor(data["bits"], "bits", inputs, seen, hashes)
    scores = check_actor(data["actor"], "actor", inputs, seen, hashes)
    limits = {"matching": scores["pair"], "different": scores["different"]}
    return scores, screen(limits), seen


def valid_sha(v):
    return isinstance(v, str) and len(v) == 64 and all(t in "0123456789abcdef" for t in v)


def diagnostic(run, base):
    prefill.guard(run, "m4")
    setup, *rows = run["rows"]
    ref = base["actor"]["P"]["rows"][1]
    require(len(rows) == 36 and valid_sha(setup["before"]) and
            setup["platform"] == "darwin" and setup["version"] == "go1.27.1" and
            setup["prompts"] == ref["Prompt"], "suffix probe configuration")
    gold = rows[0]
    require([v[0] for v in gold["values"]] == [v["Logits"][0] for v in ref["Probe"]]
            and all(len(v) == 2 and valid_sha(v[1]) for v in gold["values"])
            and gold["first"] == [1475, 11] and gold["workspace"] == 4959232,
            "suffix reference")
    design = prefill.read(HERE / "suffix-design.json")
    orders = design["orders"]
    require(orders == ["PETQ", "EQPT", "QTEP", "TPQE"] and
            design["conditioning"] == orders[0] and design["groups"] == ["AB", "BA"] and
            design["shared"] == dict(P=0, E=8, Q=12, T=15), "suffix design")
    timed = defaultdict(list)
    for j, obs in enumerate(rows):
        trial = j // 4 - 1
        arm = orders[max(trial, 0) % 4][j % 4]
        require(obs["arm"] == arm and obs["round"] == trial and
                obs["inputs"] == design["groups"][int(trial >= 4)] and
                obs["shared"] == design["shared"][arm], "suffix trial order")
        require(all(obs[key] == gold[key] for key in ("first", "workspace", "values")),
                "suffix answer, KV or scratch")
        first, second = obs["ns"]
        require(0 <= obs["copy"] <= first and second > 0 and
                (first == 0) == (arm == "P"), "suffix clock")
        if trial >= 0:
            timed[arm].append(obs)
    med = statistics.median
    result = {}
    for arm, obs in timed.items():
        ratios = [sum(x["ns"]) / sum(p["ns"]) for x, p in zip(obs, timed["P"])]
        wins = sum(r < 1 for r in ratios)
        by_order = [med(ratios[:4]), med(ratios[4:])]
        result[arm] = dict(median_ms=med(sum(x["ns"]) for x in obs) / 1e6,
                           ratio=med(ratios), wins=wins, by_order=by_order,
                           copy_ms=med(x["copy"] for x in obs) / 1e6,
                           passed=med(ratios) <= .95 and wins >= 6 and max(by_order) < 1)
    eligible = [arm for arm, stats in result.items() if stats["passed"]]
    require(min(eligible, key=lambda a: result[a]["ratio"], default=None) == "T",
            "T did not win the last-chunk screen")
    return result


def compute(data):
    base = previous()
    require(data["binary"] == {"D": base["binary"]["m4"]["D"], "P": SERVER}
            and data["probes"] == PROBES and data["revision"] == stage.CANDIDATE
            and data["model"] == base["models"]["m4"], "build identity")
    expected = dict(base["source"])
    expected["cmd/monolith/monolith.go"] = "b3d7677db7fdec3395bee92a3e33abcd1e844b85602f503f4aaac15dd73584ea"
    require(data["source"] == expected, "runtime delta")
    isolated = diagnostic(data["suffix"], base)
    scores, misses, seen = actor(base, data)
    require(misses and data["http"] == {} and data["stopped"] == [],
            "this study stopped at the actor controls")
    control = placebo.verify(data["control"], seen)
    return dict(suffix=isolated, actor=scores, control=control), sorted("actor/" + v for v in misses)


COVERAGE = "cffb3610574103ff7a6422a010d656451fd6ae2babd0c954e6d30407fdbb481f"


def verify(data, decision, release=False):
    results, misses = compute(data)
    require(results == decision["results"] and misses == decision["misses"] and
            decision["status"] == "candidate", "decision drift")
    prefill.host_samples.verify(data, HERE, COVERAGE)
    if release:
        require(not misses, "unmet performance criteria " + ", ".join(misses))
    return results


def load():
    record = prefill.read(HERE / "candidate.json")
    for name in FILES:
        require(prefill.digest(HERE / name) == record["files"][name], "changed file " + name)
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, record


def check_source(data):
    root = HERE.parents[2]
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder)
        # Replay against the measured parent, including after the cancellation
        # accounting fix. Never apply the historical patch to the live checkout.
        original = subprocess.check_output(
            ["git", "archive", prefill.PAIR, "go.mod", "go.sum", "cmd/monolith"], cwd=root)
        subprocess.run(["tar", "-xf", "-"], cwd=target, input=original, check=True)
        require(prefill.current_sources(target) == previous()["source"], "different pre-study production sources")
        archive = gzip.decompress((HERE / "candidate.patch.gz").read_bytes())
        subprocess.run(["git", "apply", "--no-index", "--include=cmd/monolith/monolith.go", "-"],
                       cwd=target, input=archive, check=True)
        require(prefill.current_sources(target) == data["source"], "different candidate sources")


if __name__ == "__main__":
    args = sys.argv[1:]
    require(args in ([], ["--check-source"], ["HEAD"]),
            "usage: suffix.py [--check-source | HEAD]")
    data, record = load()
    result = verify(data, record, release=args == ["HEAD"])
    if args == ["--check-source"]:
        check_source(data)
    print("Fixed last chunk", result["suffix"]["T"])
    for group, metrics in result["actor"].items():
        print(group, *(f"{k}={metrics[k]['ratio']:.4f}"
                       for k in ("lead", "follow", "last", "lead_gap", "gap")))
    print("Identical settings, four-pair ratios", result["control"]["four_pair_ratios"])
    print("Status", record["status"], record["misses"])
