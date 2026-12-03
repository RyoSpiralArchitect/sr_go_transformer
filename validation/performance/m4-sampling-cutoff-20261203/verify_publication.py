#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay both gates and compare the designated release commit with the measured source."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

import http_gate
import sampler_bench

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "m4-q8-head-single-20261202"))
from verify_release import verify


def read(name):
    return json.loads((HERE / name).read_bytes())


def sampler_score(raw):
    rows = [json.loads(line) for line in raw.splitlines()]
    for row in rows:
        if set(row["metrics"]) != {str(n) for n in sampler_bench.SIZES}:
            raise ValueError("unexpected benchmark shapes")
        for ns, storage, allocations in row["metrics"].values():
            if (not isinstance(ns, str) or Fraction(ns) <= 0 or
                    any(type(n) is not int or n < 0 for n in (storage, allocations))):
                raise ValueError("invalid benchmark measurement")
    return sampler_bench.score(rows)


def chosen_arm(sampler_passed, http_passed, decision, raw):
    arm = "B" if sampler_passed and http_passed else "A"
    if (decision["sampler_passed"] is not sampler_passed or decision["http_passed"] is not http_passed or
            decision["shipped"] != arm or decision["bench_jsonl_sha256"] != hashlib.sha256(raw).hexdigest()):
        raise ValueError("decision disagrees with the archived sampler or HTTP evidence")
    return arm


def verify_publication(ref):
    raw = (HERE / "bench.jsonl").read_bytes()
    micro = sampler_score(raw)
    http = http_gate.score(HERE / "http.jsonl")
    if micro != read("bench-score.json") or http != read("http-score.json"):
        raise ValueError("archived scores differ from journal replay")
    arm = chosen_arm(micro["passed"], http["passed"], read("decision.json"), raw)
    manifests = read("production-sources.json")
    for name in ("bench-binaries.json", "binaries.json"):
        binaries = read(name)
        if any(binaries[k]["revision"] != manifests[k]["revision"] for k in ("A", "B")):
            raise ValueError(f"{name} revisions differ from measured sources")
    # Only ref must exist locally. The hashes of both original trees are archived.
    revision = verify(ref, manifests[arm])
    return f"{revision} matches measured arm {arm} ({manifests[arm]['revision']})"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref", help="publication commit, branch, or tag")
    print(verify_publication(parser.parse_args().ref))
