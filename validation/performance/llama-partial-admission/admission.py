# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the admission experiment and conditionally release a passing record."""

import gzip
import json
from pathlib import Path
import sys

import admission_check as check
import admission_clients as clients
from stagger import require
import integration

HERE = Path(__file__).resolve().parent
MEASURED = "78eeae751a19258022ca02c4748fc315361ab7ec8ecdb1cb85bea76cb2b9c828"
REVIEWED = "6ad4cf61103f7b5ccd00be9751a283a814370fa2a573b864b57f214ee86da22d"
FILES = ("protocol.txt", "inputs.json", "measurements.json.gz", "stage_admission.py",
         "admission_check.py", "admission_clients.py", "make_partial_inputs.py")
INPUTS = "29d00c2e0dc4ab849fce07da16aa84dd3889c9d7f230b5c1349039341d256781"
CANDIDATE = "95fb19378d2f8bfe742a4b80dd3202cdfaa14b9f9f35d4e1e17b6537b2c2bd90"
audit = check.paired.prefill


def compute(data):
    base, _ = check.paired.load()
    require(data["binary"] == check.SERVERS and data["probes"] == check.PROBES
            and data["base"] == check.stage.BASE and data["revision"] == check.stage.RUNTIME
            and data["model"] == base["model"] and data["stopped"] == [], "build identity")
    expected = dict(base["source"])
    expected["cmd/monolith/monolith.go"] = CANDIDATE
    require(data["source"] == expected, "source identity")
    require(audit.digest(HERE / "inputs.json") == INPUTS, "input manifest")
    inputs = audit.read(HERE / "inputs.json")
    seen, hashes = check.reference(inputs)
    require(set(data["bits"]) == {"D", "P"}, "missing independent reference")
    for mode in ("D", "P"):
        check.check(data["bits"][mode], mode, inputs, seen, hashes)
    result = {"actor": check.check(data["actor"], "actor", inputs, seen, hashes)}
    issues = ["actor/" + v for v in check.misses(result["actor"])]
    require(len(data["http"]) == (0 if issues else 2), "unexpected HTTP inventory")
    combined = {}
    for i, record in enumerate(data["http"]):
        audit.guard(record, "m4")
        pairs, late = clients.verify(record["rows"], i, seen, historical=True)
        combined.update(pairs)
        result["wave" + str(i)] = check.summarize(pairs)
        issues.extend("http/" + k for k in late)
    if combined:
        result["http"] = check.summarize(combined)
        issues.extend("http/" + k for k in check.misses(result["http"]))
    return result, sorted(issues)


COVERAGE = "572221b9598a50c827c75c52a98b3a6c10d9ae20395161e58b3355cdf36e3476"


def verify(data, decision, release=False):
    results, issues = compute(data)
    require(results == decision["results"] and issues == decision["misses"] and
            decision["status"] == ("candidate" if issues else "passed"), "decision drift")
    audit.host_samples.verify(data, HERE, COVERAGE)
    if release:
        require(not issues, "unmet performance criteria " + ", ".join(issues))
    return results


def load():
    paths = [HERE / name for name in ("decision.json", "candidate.json") if (HERE / name).is_file()]
    require(len(paths) == 1, "expected one record")
    record = audit.read(paths[0])
    require((paths[0].name == "decision.json") == (record["status"] == "passed"),
            "wrong publication status")
    require(record["files"]["measurements.json.gz"] ==
            "bbe7314270b3c7603b975ff2b797db79d76092f3150d53c7d365bd047ba97f15",
            "unrecognized historical archive")
    for name in FILES:
        folder = HERE / "measured" if name == "admission_clients.py" else HERE
        require(audit.digest(folder / name) == record["files"][name], "changed file " + name)
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, record


if __name__ == "__main__":
    args = sys.argv[1:]
    require(args in ([], ["--check-source"], ["HEAD"]),
            "usage: admission.py [--check-source | HEAD]")
    data, record = load()
    result = verify(data, record, release=args == ["HEAD"])
    if args:
        integration.verify(HERE.parents[2], data["source"], MEASURED, REVIEWED, args == ["HEAD"])
    for label, groups in result.items():
        for group, metrics in sorted(groups.items()):
            print(label, group, *(f"{k}={metrics[k]['ratio']:.4f}"
                                  for k in ("lead", "follow", "lead_last", "last", "lead_gap", "gap")))
    print("Status", record["status"], record["misses"])
