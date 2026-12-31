# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay in-flight prefill evidence without model weights, a network or a running server."""

import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

import host_samples
import verify_actor
from intel import intel_order
from stage import BASE, PAIR
from stagger import require, schedule
from verify_http import screen, summarize, verify_http
from verify import check_host, committed_sources, current_sources

HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parent / "m4-llama-gate-ttft/measurements.json.gz"
BASE_DIGEST = "573bf9fbad7fd4d3417cf1eb80042fc4f52deffcc9929e79ebbaab5f23e2640c"
SOURCES = ("go.mod", "go.sum", "cmd/monolith/monolith.go")


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load():
    decision = read(HERE / "candidate.json")
    for name in ("measurements.json.gz", "inputs.json", "study.go.txt", "fingerprints.go.txt",
                 "prepare.py", "stage.py", "stagger.py", "intel.py", "protocol.txt"):
        require(digest(HERE / name) == decision["files"][name], "archive changed " + name)
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, decision


def previous(data):
    require(digest(REFERENCE) == BASE_DIGEST, "changed #120 evidence")
    old = json.loads(gzip.decompress(REFERENCE.read_bytes()))
    require(data["revisions"] == dict(D=BASE, P=PAIR) and
            data["models"]["m4"] == old["model"] and
            data["binary"]["m4"]["D"] == old["builds"]["K"]["binary"],
            "unexpected reference build")
    runtime = data["source"]
    changed = {p for p, h in old["builds"]["K"]["source"].items() if runtime.get(p) != h}
    require(changed == {"cmd/monolith/monolith.go"} and
            set(runtime) == set(old["builds"]["K"]["source"]) and
            all(p in runtime for p in SOURCES), "unexpected source delta")
    seen = {}
    for value in old["waves"].values():
        for row in value["obs"]:
            for name, stream in zip(row.get("cohort", ""), row.get("streams", [])):
                key = name, row["n"], row["limit"]
                signature = stream["ids"], stream["text"], stream["finish"], len(stream["times"])
                require(seen.setdefault(key, signature) == signature, "inconsistent #120 result")
    return seen


def guard(run, host, *, interrupted=False):
    log = run["host"]
    if host == "m4":
        check_host(log)
        pre = run["pre"]
        require(len(pre) >= 5 and all(row["step"] == k for k, row in enumerate(pre)) and
                all(row["ac"] and row["load"] <= 10 and row["space"] >= 4096 and
                    row["free"] >= 56 and row["swapouts"] == log[0]["swapouts"]
                    for row in pre[-5:]), "missing M4 preflight")
        times = [r["elapsed"] for r in log[1:-1]]
        limit = 6 if interrupted else 4
        require("elapsed" not in log[0] and "elapsed" not in log[-1] and times[0] == 0
                and all(0 < y - x <= limit for x, y in zip(times, times[1:])),
                "M4 host sample order")
        if "rows" in run:
            require(host_samples.minimum_ns(run["rows"]) <= (times[-1] + 4) * 1e9,
                    "insufficient host coverage")
        return
    require(len(log) >= 7 and all(len(x["pool"]) == 4 for x in log) and
            all(x["stage"] == "ready" and x["busy"] <= 1 and
            sum(x["pool"]) <= .25 and x["available"] >= 28672 for x in log[:6]),
            "missing Intel preflight")
    require(all(x["stage"] == "running" for x in log[6:]) and
            all(x["disk"] >= 10240 and x["available"] >= 20480 and x["other"] <= 2 and
                x["swap"] == log[0]["swap"] for x in log), "Intel host limits")
    if "rows" in run:
        require(host_samples.minimum_ns(run["rows"]) <= (len(log) - 6) * 4e9,
                "insufficient Intel host coverage")


def compute(data):
    seen = {"m4": previous(data), "intel": {}}
    inputs = read(HERE / "inputs.json")
    require(data["toolchain"] == "go1.27.1" and data["intel_tokens"] ==
            {arm: {k: v["ids"] for k, v in inputs.items()} for arm in "DP"},
            "different compiler or input IDs")
    require(set(data["probe"]) == {"D", "P", "actor"} and
            set(data["binary"]) == set(data["models"]) == {"m4", "intel"} and
            all(set(x) == {"D", "P"} and x["D"] != x["P"] for x in data["binary"].values()),
            "build inventory")
    fingerprints = {}
    require(set(data["actor"]) == {"D", "P", "actor"}, "incomplete actor screen")
    for mode in ("D", "P", "actor"):
        run = data["actor"][mode]
        guard(run, "m4")
        actor = verify_actor.check_run(run, mode, inputs, seen["m4"], fingerprints)
    require(len(fingerprints) == 5, "incomplete logit/KV coverage")
    summary = {"actor": actor}
    misses = ["actor/" + v for v in verify_actor.misses(actor)]
    http = data["http"]
    require(set(http) in ({"intel-64", "m4-64"}, {"intel-64", "m4-64", "m4-1024"}),
            "incomplete platform set")
    for label, waves in sorted(http.items()):
        host, length = label.split("-")
        plans = schedule if host == "m4" else intel_order
        require(len(waves) == 2, "both crossed waves are required")
        pairs = {}
        for wave, run in enumerate(waves):
            guard(run, host)
            pairs.update(verify_http(run["rows"], int(length), wave, True,
                                     data["binary"][host], seen[host], plans))
        summary[label] = summarize(pairs)
        misses.extend(label + "/" + key for key in screen(summary[label]))
    require(("m4-1024" in http) == (not any(k.startswith("m4-64/") for k in misses)),
            "long confirmation only after short criteria pass")
    return summary, sorted(misses)


COVERAGE = "be0f5dd20d116fa080396d65b4e8615838dda967af3b4c30f094a58fd514bf66"


def verify(data, decision, publication=False):
    summary, misses = compute(data)
    require(summary == decision["results"] and misses == decision["misses"] and
            decision["status"] == ("candidate" if misses else "passed"), "decision drift")
    host_samples.verify(data, HERE, COVERAGE)
    if publication:
        require(not misses, "unmet performance criteria " + ", ".join(misses))
    return summary


def main():
    args = sys.argv[1:]
    require(args in ([], ["--check-source"], ["HEAD"]),
            "usage: audit.py [--check-source | HEAD]")
    data, decision = load()
    summary = verify(data, decision, publication=args == ["HEAD"])
    if args:
        read_source = committed_sources if args == ["HEAD"] else current_sources
        require(read_source(HERE.parents[2]) == data["source"], "different production sources")
    for label, groups in summary.items():
        for group, metrics in sorted(groups.items()):
            print(label, group, *(f"{k}={metrics[k]['ratio']:.4f}"
                                  for k in ("lead", "follow", "last", "lead_gap", "gap")))
    print("Status", decision["status"], decision["misses"])


if __name__ == "__main__":
    main()
