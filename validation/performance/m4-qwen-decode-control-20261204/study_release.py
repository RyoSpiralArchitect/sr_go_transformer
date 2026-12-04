#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay each measurement independently, then verify the selected production tree."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"m4-q8-head-single-20261202"))
from verify_release import verify


def read(p):
    return json.loads(p.read_bytes())


def check_caller_routes(study):
    path = study / "caller-routes.json"
    receipt = read(path)
    candidate = read(study / "http/http-freeze.json")["arms"]["B"]
    expected_cells = [
        dict(caller=caller, prompt_tokens=length, prefill_width=width,
             prefill_forwards=length // width, long_prompt_entries=(length - 1024) // width,
             one_row_decodes=7)
        for caller, width in (("generate", 16), ("http", 32))
        for length in (1024, 1056)
    ]
    expected = dict(
        revision=candidate["revision"], go=candidate["go"],
        production_sha256=candidate["sources"]["cmd/monolith/monolith.go"],
        fixture_sha256=sha256((study / "caller_routes_test.go.txt").read_bytes()).hexdigest(),
        driver_sha256=sha256((study / "check_caller_routes.py").read_bytes()).hexdigest(),
        cells=expected_cells,
    )
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("caller route counts or measured inputs differ")
    # Bind the original instrumented source digest alongside all observed counts.
    return sha256(path.read_bytes()).hexdigest()


def replay(study=HERE):
    phases = (
        ("short", ["short_score.py", study/"short"], study/"short/result.json"),
        ("historical", ["historical.py","score",study/"historical"], study/"historical/result.json"),
        ("samekv", ["samekv/replay.py",study/"samekv"], study/"samekv/result.json"),
        ("http", ["long_http.py","score",study/"http"], study/"http/result.json"),
    )
    results = {}
    for name, command, path in phases:
        script, *args = command
        result = json.loads(subprocess.check_output([sys.executable,"-B","-S",study/script,*args]))
        if result != read(path):
            raise ValueError(f"published {name} result differs from raw replay")
        results[name] = result
    journals = ["short/ordinary.jsonl","short/diagnostic.jsonl","historical/historical.jsonl",
                "samekv/samekv.jsonl","http/http.jsonl"]
    previous = -1
    for name in journals:
        lines = (study/name).read_bytes().splitlines()
        clock = "clock" if name == "samekv/samekv.jsonl" else "time_ns"
        start, end = json.loads(lines[0])[clock], json.loads(lines[-1])[clock]
        if not previous < start < end:
            raise ValueError("overlapping or unsorted timing phases at " + name)
        previous = end
    def warmup_outputs(path):
        rows = (json.loads(line) for line in path.read_bytes().splitlines())
        return [[(r["tokens"],r["done"]) for r in row["responses"]]
                for row in rows if row["event"]=="warm"]
    previous_http = study.parent/"m4-qwen-prefill-20261204"/"http.jsonl"
    warmups = warmup_outputs(study/"http"/"http.jsonl")
    if len(warmups) != 4 or warmups != warmup_outputs(previous_http):
        raise ValueError("historical warmup outputs differ")
    samekv, http = results["samekv"], results["http"]
    selected = "B" if samekv["exact"] and samekv["passed"] and http["passed"] else "A"
    return {"caller_routes_sha256":check_caller_routes(study), "same_kv_passed":samekv["passed"], "streaming_passed":http["passed"],
            "historical_body_penalty_reproduced":results["historical"]["stable_body_penalty"],
            "shipped_http_arm":selected}


def check(ref):
    decision = replay()
    if read(HERE/"decision.json") != decision:
        raise ValueError("published decision mismatch")
    arm = decision["shipped_http_arm"]
    manifest = read(HERE/"http/http-freeze.json")["arms"][arm]
    commit = verify(ref,manifest)
    return f"{commit} matches HTTP arm {arm} ({manifest['revision']})"


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref")
    print(check(parser.parse_args().ref))
