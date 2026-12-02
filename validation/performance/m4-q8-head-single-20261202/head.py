#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare the captured screen's winner against #101 in the ordinary decoder."""
import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
RELEASE = HERE.parent / "m4-q8-head-four-20261202"
sys.path.insert(0, str(HERE.parent / "m4-down-four-outputs-20261202"))
from ordinary import down, probe, require

SPEC = json.loads((HERE / "protocol.json").read_bytes())


def read(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    with path.open("x") as stream:
        print(json.dumps(value, indent=2, allow_nan=False), file=stream)


def design():
    down.design()
    for key, path in (("ordinary_protocol", down.HERE / "protocol.json"),
                      ("parent_protocol", RELEASE / "protocol.json"), ("parent_builds", RELEASE / "builds.json"),
                      ("parent_routing", RELEASE / "routing.json")):
        require(probe.sha(path) == SPEC[key], "changed parent study: " + key)
    revisions = SPEC["revisions"]
    require(set(revisions) == set("ABC") and len(set(revisions.values())) == 3 and
            all(re.fullmatch("[0-9a-f]{40}", r) for r in revisions.values()) and
            SPEC["target_sessions"] == 1 and SPEC["executor_bytes"] == 120, "invalid arm design")


def check_arms(manifest):
    reference = read(RELEASE / "builds.json")["B"]
    require(set(manifest) == set("ABC") and
            all(manifest["A"][k] == reference[k] for k in ("sources", "binary")),
            "baseline differs from adopted #101 executable or source")
    require(all(manifest[label]["revision"] == SPEC["revisions"][label] for label in "ABC") and
            len({manifest[label]["binary"] for label in "ABC"}) == 3, "wrong ordinary arm identities")


def build(fixture, out, go):
    design()
    env = probe.isolated_go_environment()
    require(probe.command(go, "version", env=env) == down.SPEC["go"], "unexpected compiler")
    out.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for label, ref in SPEC["revisions"].items():
        manifest[label] = dict(revision=ref, **down.compile_files(down.sources(fixture, ref), out / label, go, env))
    check_arms(manifest)
    write_json(out / "builds.json", manifest)


def identities():
    design()
    check_arms(read(HERE / "builds.json"))
    import capture
    import reference

    files = [HERE / "head.py", HERE / "capture.go.txt", RELEASE / "reference.py", RELEASE / "reference.go.txt"]
    files += [Path(module.__file__).resolve() for module in (capture, reference)]
    files += [Path(sys.modules[name].__file__).resolve() for name in (
        "ordinary", "measure_tiles", "assess_tiles", "experiment", "assess_real", "kernels",
        "down", "trial", "score", "replay", "barrier", "study", "build", "measure", "probe", "run", "variants")]
    pins = {name.replace(".", "_"): probe.sha(HERE / (name + ".json")) for name in
            ("protocol", "build", "builds", "reference", "ablation", "routing",
             "reference.build", "ablation.build", "routing.build")}
    pins["drivers"] = {str(p.relative_to(HERE.parent)): probe.sha(p) for p in files}
    return pins


def screen_result(path):
    from capture import score_screen
    from reference import verify

    require(read(HERE / "pins.json") == identities(), "study differs from frozen pins")
    require(verify()["passed"], "ordinary head witness failed")
    result = score_screen(path)
    require(result["journal_sha256"] == probe.sha(path) and result["selected"] in ("A", "B", "C")
            and result["passed"] == (result["selected"] != "A"), "inconsistent projection screen")
    return result


@contextmanager
def paired_view(selected, builds=None):
    # The inherited runner uses B for its second executable. Bind that label to
    # the selected arm's exact manifest and executable before every collection.
    all_builds = read(HERE / "builds.json")
    require(selected in ("B", "C"), "no candidate selected")
    if builds is not None:
        require(read(builds / "builds.json") == all_builds, "supplied binaries differ from frozen build")
    with TemporaryDirectory() as tmp:
        view = Path(tmp)
        (view / "protocol.json").symlink_to(HERE / "protocol.json")
        write_json(view / "builds.json", {"A": all_builds["A"], "B": all_builds[selected]})
        if builds is not None:
            for label, arm in (("A", "A"), ("B", selected)):
                (view / label).symlink_to((builds / arm).resolve(), target_is_directory=True)
        yield view


def run(models, builds, out, screen_path):
    screen = screen_result(screen_path)
    require(screen["passed"], "projection screen did not qualify a candidate")
    selected = screen["selected"]
    out.mkdir(parents=True, exist_ok=False)
    with paired_view(selected, builds) as view, (out / "collection.jsonl").open("x", buffering=1) as ledger:
        for name, model in down.SPEC["order"]:
            begin = time.monotonic_ns()
            down.run(model, models[model], view, out / name, False, archive=view,
                     candidate_executor_bytes=SPEC["executor_bytes"])
            stamp = dict(block=name, begin=begin, end=time.monotonic_ns(), selected=selected,
                         screen=screen["journal_sha256"], sha256=probe.sha(down.journal_path(out, name)))
            print(json.dumps(stamp), file=ledger)


def single_rounds(path, first_wave, seen):
    # down.score has checked the complete schedule, signatures and raw fields.
    times = defaultdict(Counter)
    for event in map(json.loads, path.read_bytes().splitlines()):
        if event["event"] != "decode":
            continue
        ns = tuple(event["result"]["Ns"])
        key = event["sessions"], ns
        require(key not in seen, "reused Llama replay timings")
        seen.add(key)
        if event["sessions"] == SPEC["target_sessions"]:
            times[event["wave"] + first_wave, event["round"]][event["label"]] += sum(ns)
    return [(wave, times[wave, rnd]) for wave, rnd in sorted(times)]


def ordinary(directory, screen, view):
    order, limits = down.SPEC["order"], down.SPEC["gate"]
    parent = read(down.PRIOR / "protocol.json")
    stamps = list(map(json.loads, (directory / "collection.jsonl").read_bytes().splitlines()))
    require(len(stamps) == len(order), "incomplete ordinary collection")
    blocks, target, seen = {}, [], set()
    last_end = first_wave = 0
    for (name, model), stamp in zip(order, stamps):
        path = down.journal_path(directory, name)
        require(stamp["block"] == name and stamp["sha256"] == probe.sha(path) and
                stamp["selected"] == screen["selected"] and stamp["screen"] == screen["journal_sha256"] and
                type(stamp["begin"]) is int and type(stamp["end"]) is int and last_end < stamp["begin"] < stamp["end"],
                "incorrect order, interval, screen, selected arm or block digest")
        last_end = stamp["end"]
        block = down.score(model, path, archive=view, protocol_sha=probe.sha(view / "protocol.json"),
                           builds_sha=probe.sha(view / "builds.json"), candidate_executor_bytes=SPEC["executor_bytes"])
        block.pop("passed")
        for session, case in block["sessions"].items():
            case.pop("passed")
            checks = dict(memory=block["min_free_percent"] >= limits["min_free_percent"] and
                          block["new_swapouts"] <= limits["max_new_swapouts"],
                          allocations=case["median_allocations"]["A"] == case["median_allocations"]["B"],
                          bytes=case["median_allocated_bytes"]["A"] == case["median_allocated_bytes"]["B"])
            if model == down.SPEC["target"] and int(session) == SPEC["target_sessions"]:
                target.extend(single_rounds(path, first_wave, seen))
                first_wave += len(parent["waves"])
            else:
                checks["control_median"] = case["median_paired_time_ratio"] <= limits["control_max_median_ratio"]
                checks["control_waves"] = max(case["wave_ratios"]) <= limits["control_max_wave_ratio"]
            case["checks"] = checks
        blocks[name] = block
    rule = dict(max_median_time_ratio=limits["target_max_median_ratio"],
                min_faster_rounds=limits["target_min_faster_rounds"],
                min_rounds_both_candidate_samples_beat_both_controls=limits["target_min_separated_rounds"],
                max_wave_time_ratio_exclusive=limits["target_max_wave_ratio_exclusive"])
    result = down.summarize_rounds(target, SPEC["target_sessions"], dict(parent, limits=rule))
    guards = all(all(case["checks"].values()) for block in blocks.values() for case in block["sessions"].values())
    return dict(blocks=blocks, target=result, controls_and_memory_passed=guards, passed=result["passed"] and guards)


def decision(directory, screen_path):
    screen = screen_result(screen_path)
    selected = screen["selected"]
    if selected == "A":
        require(not directory.exists(), "ordinary collection exists after failed screen")
        report = None
    else:
        with paired_view(selected) as view:
            report = ordinary(directory, screen, view)
    adopt = report is not None and report["passed"]
    return dict(screen_sha256=screen["journal_sha256"], selected=selected, screen_passed=screen["passed"],
                ordinary=report, adopt=adopt, shipped=selected if adopt else "A")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    for key in ("fixture", "out"):
        b.add_argument(key, type=Path)
    b.add_argument("--go", default="go")
    sub.add_parser("pin")
    r = sub.add_parser("run")
    for key in ("llama", "qwen", "gpt2", "builds", "out"):
        r.add_argument(key, type=Path)
    r.add_argument("--screen", type=Path, required=True)
    s = sub.add_parser("decision")
    s.add_argument("directory", type=Path)
    s.add_argument("--screen", type=Path, required=True)
    args = cli.parse_args()
    if args.action == "build":
        build(args.fixture.resolve(), args.out.resolve(), args.go)
    elif args.action == "pin":
        write_json(HERE / "pins.json", identities())
    elif args.action == "run":
        run({"llama32-3b": args.llama, "qwen25": args.qwen, "gpt2": args.gpt2},
            args.builds.resolve(), args.out.resolve(), args.screen.resolve())
    else:
        print(json.dumps(decision(args.directory, args.screen.resolve()), indent=2, allow_nan=False))
