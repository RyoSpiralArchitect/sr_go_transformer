#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the scoped singleton optimization evidence and production tree."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"m4-q8-head-single-20261202"))
from verify_release import verify


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def replay(folder, script, archive, *args):
    path = folder / archive
    actual = json.loads(subprocess.check_output([sys.executable,"-B","-S",folder/script,*args,"score",path]))
    if actual != read(path/"result.json"):
        raise ValueError("archived timing results differ for "+archive)
    return actual


def phases(folder):
    result = {}
    for order in ("AB","BA"):
        path = folder/"phase"/order
        scored = read(path/"result.json")
        freeze = read(path/"freeze.json")
        lines = (path/"http.jsonl").read_bytes().splitlines()
        first,last = map(json.loads,(lines[0],lines[-1]))
        if (scored["order"] != order or scored["primer"] != 128 or not scored["exact_stream_parity"]
            or scored["journal_sha256"] != digest(path/"http.jsonl")
            or freeze["phase_probe_sha256"] != digest(folder/"phase.py")
            or freeze["primary_sha256"] != digest(folder.parent/"m4-qwen-http8-20261204/controls/result.json")
            or scored["freeze_sha256"] != first["freeze_sha256"] or first["freeze_sha256"] != digest(path/"freeze.json")
            or scored["trace_sha256"] != last["trace_sha256"]):
            raise ValueError("diagnostic evidence differs for "+order)
        for window in scored["windows"].values():
            for arm in "AB":
                if sum(window["phase_ns"][arm].values()) != window["joined_ns"][arm]:
                    raise ValueError("invalid phase sum for "+order)
        result[order] = {"start_ns":first["time_ns"],"end_ns":last["time_ns"]}
    return result


def decide(folder=HERE):
    history = replay(folder,"history.py","history")
    qkv = replay(folder,"fixed.py","qkv")
    diagnostic = phases(folder)
    combined = replay(folder,"combined.py","combined","fixed")
    ordered = (history,qkv,diagnostic["AB"],diagnostic["BA"],combined)
    if any(a["end_ns"] >= b["start_ns"] for a,b in zip(ordered,ordered[1:])):
        raise ValueError("overlapping timing phases")
    if qkv["passed"]:
        raise ValueError("this combined experiment requires the preceding QKV-only hold")
    ordinary = None
    if combined["passed"]:
        ordinary = replay(folder,"combined.py","http","http")
        arm = read(folder/"combined-arm.json")
        if (arm["revision"] != read(folder/"combined/B.json")["revision"]
            or combined["end_ns"] >= ordinary["start_ns"]):
            raise ValueError("ordinary confirmation and fixed-KV revision or chronology differ")
    elif (folder/"http").exists():
        raise ValueError("confirmation should follow a passing fixed-KV screen")
    selected = "combined" if ordinary and ordinary["passed"] else "control"
    if selected == "combined":
        witness = read(folder/"witness.json")
        if (witness["revision"] != read(folder/"combined-arm.json")["revision"]
            or witness["measured_build"] != read(folder/"combined/B.json")["binary_sha256"]
            or witness["workers"] != 4 or witness["grouped_calls"] != {
                mode: {"grouped_calls":[24]*7,"gate_up_calls":[24]*7} for mode in ("isolated","post")
            }):
            raise ValueError("no exact per-layer grouped route witness")
    return dict(
        qkv_passed=qkv["passed"],combined_fixed_passed=combined["passed"],
        combined_http_passed=ordinary["passed"] if ordinary else None,
        selected=selected,
    )


def check(revision):
    decision = decide()
    if decision != read(HERE/"decision.json"):
        raise ValueError("checked-in decision differs")
    manifest = read(HERE/"combined-arm.json") if decision["selected"] == "combined" else read(
        HERE.parent/"m4-qwen-http8-20261204/long/freeze.json")["arms"]["A"]
    return f"{verify(revision,manifest)} matches {decision['selected']} ({manifest['revision']})"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ref")
    print(check(cli.parse_args().ref))
