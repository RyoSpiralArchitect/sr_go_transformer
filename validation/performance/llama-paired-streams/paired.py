# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Offline verification of paired prompt reuse plus the opt-in mixed head."""

from collections import defaultdict
import gzip
import json
from pathlib import Path
import sys

import stage_paired as stage
import suffix
import audit as prefill
from stagger import require
import integration
import verify_actor as va
from verify_http import screen, summarize
import clients

HERE = Path(__file__).resolve().parent
MEASURED = "2233c48d827eca6d58efaa4e488ca3dc55020ea80db2ef4b16dec8fbff70fb25"
REVIEWED = "f2e5fe5c9f9172ff448b83778e3e7205d5480f67216ecaf287348d8eb23ed38f"
SERVER = "9a12b940b084db38f32d5105f2144062e9d253b7fa538d6b35119aa7dfb04661"
PROBES = {"bits": "63cb239436e22946e1382757e423b1871ff348d0e5af2b69eef630167667417f",
          "actor": "f4dd8301981a8593dc895aba8d99720f08e10b497b2ad937db261c5a2fee061c"}


def reference():
    base = suffix.previous()
    inputs = prefill.read(prefill.HERE / "inputs.json")
    seen, hashes = prefill.previous(base), {}
    for mode in ("D", "P"):
        va.check_run(base["actor"][mode], mode, inputs, seen, hashes)
    return base, inputs, seen, hashes


def check_run(run, mode, inputs, seen, hashes):
    prefill.guard(run, "m4")
    setup, *rows = run["rows"]
    plan = stage.scenarios(mode)
    require(setup["version"] == "go1.27.1" and setup["prompt"] == inputs["A1024"]["ids"]
            and setup["load"] > 0 and len(rows) == len(plan), "actor inventory")
    pairs = defaultdict(dict)
    for row, case in zip(rows, plan):
        require(row["Case"] == case, "actor order")
        n, arm, order = case["Length"], case["Arm"], case["Order"]
        together = case["Delay"] == 0
        if arm == "P" and "C" not in order:
            suffix.terminal(row, n, together)
        else:
            va.check_ticks(row, n, False, together)
        require(row["Mixed"] == (7 if arm == "P" and "C" in order else 0), "mixed routing")
        for key in ("Prompt", "IDs", "Text", "Reason", "Times"):
            require(len(row[key]) == 2, "actor width")
        for i, letter in enumerate(order):
            k = letter, n, 8
            result = row["IDs"][i], row["Text"][i], row["Reason"][i], len(row["Times"][i])
            require(row["Prompt"][i] == inputs[letter + str(n)]["ids"]
                    and result == seen[k], "actor answer")
            if mode == "bits":
                require(len(row["Probe"]) == 2 and row["Probe"][i] == hashes[k],
                        "logits, KV or position changed")
        if mode == "actor":
            require("Probe" not in row, "instrumented timing")
        values = va.timing(row["Times"])
        if mode == "actor" and case["Group"] != "warm":
            key = 0, case["Group"], case["Round"], order
            pairs[key][arm] = values
    return summarize(pairs)


def actor_summary(scores):
    return screen(dict(matching=scores["pair"], different=scores["different"]))


FILES = ("protocol.txt", "measurements.json.gz", "stage_paired.py", "clients.py")


def verify_http(waves, n, binaries, seen):
    require(len(waves) == 2, "require both reversed waves")
    all_pairs, failures = {}, []
    for index, run in enumerate(waves):
        prefill.guard(run, "m4")
        pairs, late = clients.wave(run["rows"], n, index, binaries, seen)
        all_pairs.update(pairs)
        failures.extend(late)
    scores = summarize(all_pairs)
    failures.extend(screen(scores))
    return scores, failures


def compute(data):
    base, inputs, seen, hashes = reference()
    require(data["binary"] == {"D": base["binary"]["m4"]["D"], "P": SERVER}
            and data["probes"] == PROBES and data["revision"] == stage.RUNTIME
            and data["model"] == base["models"]["m4"], "build identity")
    changed = {k for k, v in base["source"].items() if data["source"].get(k) != v}
    require(set(data["source"]) == set(base["source"]) and changed ==
            {"cmd/monolith/monolith.go", "cmd/monolith/q8_head_darwin_arm64.go"}, "runtime delta")
    check_run(data["bits"], "bits", inputs, seen, hashes)
    result = {"actor": check_run(data["actor"], "actor", inputs, seen, hashes)}
    misses = ["actor/" + v for v in actor_summary(result["actor"])]
    require(data["stopped"] == [], "unexpected interruption")
    http = data["http"]
    require(set(http) <= {"64", "1024"}, "unknown length")
    for n in ("64", "1024"):
        require((n in http) == (not misses), "wrong conditional HTTP stage " + n)
        if n in http:
            result[n], issues = verify_http(http[n], int(n), data["binary"], seen)
            misses.extend(n + "/" + key for key in issues)
    return result, sorted(misses)


COVERAGE = "07088880f5d7d1062cf0ed6be4ee0307a7fe301cf1f940673be664f119c70f54"


def verify(data, decision, release=False):
    results, misses = compute(data)
    require(results == decision["results"] and misses == decision["misses"] and
            decision["status"] == ("candidate" if misses else "passed"), "decision drift")
    prefill.host_samples.verify(data, HERE, COVERAGE)
    if release:
        require(not misses, "unmet performance criteria " + ", ".join(misses))
    return results


def load():
    paths = [HERE / name for name in ("decision.json", "candidate.json") if (HERE / name).is_file()]
    require(len(paths) == 1, "expected one record")
    record = prefill.read(paths[0])
    require((paths[0].name == "decision.json") == (record["status"] == "passed"),
            "wrong publication status")
    for name in FILES:
        require(prefill.digest(HERE / name) == record["files"][name], "changed file " + name)
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, record


if __name__ == "__main__":
    args = sys.argv[1:]
    require(args in ([], ["--check-source"], ["HEAD"]),
            "usage: paired.py [--check-source | HEAD]")
    data, record = load()
    result = verify(data, record, release=args == ["HEAD"])
    if args:
        integration.verify(HERE.parents[2], data["source"], MEASURED, REVIEWED, args == ["HEAD"])
    for label, groups in result.items():
        for group, metrics in sorted(groups.items()):
            print(label, group, *(f"{k}={metrics[k]['ratio']:.4f}"
                                  for k in ("lead", "follow", "last", "lead_gap", "gap")))
    print("Status", record["status"], record["misses"])
