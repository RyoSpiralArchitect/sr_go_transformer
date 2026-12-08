#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Witness Qwen's native Q8 head from the measured fixed-KV snapshots."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory

import fixed

prior, probe, require = fixed.prior, fixed.probe, fixed.require
TARGET = Path("cmd/monolith/q8_head_darwin_arm64.go")
FIXTURE = TARGET.with_name("fixed_comparison_test.go")
VOCAB = 151936
WIDTH = 896


def replace_once(text, old, new):
    require(text.count(old) == 1, f"route marker changed: {old!r}")
    return text.replace(old, new, 1)


def instrument(workspace, arm):
    head = workspace / TARGET
    text = replace_once(head.read_text(), "package main\n", '''package main

import "sync/atomic"

type q8RouteProjection struct {
	Rows int `json:"rows"`
	OutputsPerDot int `json:"outputs_per_dot"`
	Vocab int `json:"vocab"`
	Width int `json:"width"`
}

var q8RouteProjections []q8RouteProjection
var q8RoutePairCalls, q8RouteSingleFourCalls, q8RouteTwoRowFourCalls atomic.Uint64
''')
    marker = "\toutputsPerDot := q8HeadOutputsPerDot(e, head, rows)\n"
    text = replace_once(text, marker, marker + '''	q8RouteProjections = append(q8RouteProjections, q8RouteProjection{
		Rows: rows, OutputsPerDot: outputsPerDot, Vocab: head.Rows, Width: head.Cols,
	})
''')
    call_sites = [
        ("\t\t\ta, b, c, d := dotQ8HeadNEON(", "q8RoutePairCalls"),
        ("\t\t\t\tdotQ8HeadFourNEON(", "q8RouteTwoRowFourCalls"),
    ]
    single_four = "\t\t\t\t\tdotQ8HeadSingleFourNEON("
    if arm == "B":
        call_sites.append((single_four, "q8RouteSingleFourCalls"))
    else:
        require(single_four not in text, "unexpected four-output singleton baseline")
    for marker, counter in call_sites:
        indent = marker[:len(marker) - len(marker.lstrip("\t"))]
        text = replace_once(text, marker, f"{indent}{counter}.Add(1)\n{marker}")
    head.write_text(text)

    fixture = workspace / FIXTURE
    text = fixture.read_text()
    marker = "\tvar times [7]int64\n"
    text = replace_once(text, marker, marker + "\tvar headRoutes [7]map[string]any\n")
    marker = "\tfor i, step := range s.steps {\n"
    text = replace_once(text, marker, marker + '''		q8RouteProjections = nil
		q8RoutePairCalls.Store(0)
		q8RouteSingleFourCalls.Store(0)
		q8RouteTwoRowFourCalls.Store(0)
''')
    marker = "\t\ttimes[i] = time.Since(start).Nanoseconds()\n"
    text = replace_once(text, marker, marker + '''		headRoutes[i] = map[string]any{
			"projections": q8RouteProjections,
			"native_call_site_visits": map[string]uint64{
				"pair": q8RoutePairCalls.Load(),
				"single_row_four": q8RouteSingleFourCalls.Load(),
				"two_row_four": q8RouteTwoRowFourCalls.Load(),
			},
		}
''')
    marker = '"decode_ns": times, "signature": sig'
    fixture.write_text(replace_once(text, marker, marker + ', "head_routes": headRoutes'))


def expected_steps(arm, sessions):
    single_four = arm == "B" and sessions == 1
    outputs = 4 if single_four else 2
    calls = dict(pair=0, single_row_four=0, two_row_four=0)
    calls["single_row_four" if single_four else "pair"] = VOCAB // outputs
    return [dict(projections=[dict(rows=sessions, outputs_per_dot=outputs, vocab=VOCAB, width=WIDTH)],
                 native_call_site_visits=calls)] * 7


def build_probe(arm, record, binary, go, env):
    with fixed.staged_sources(record["revision"]) as (src, expected):
        require(all(record[key] == value for key, value in expected.items()),
                f"{arm} production or fixture source differs from the measurement")
        instrument(src, arm)
        subprocess.run([go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary,
                        "./cmd/monolith"], cwd=src, env=env, check=True)
        return {str(path): probe.sha(src / path) for path in (TARGET, FIXTURE)}


def run(snapshot, builds, measured, out, go):
    cpu = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), cpu) == fixed.HOST, "requires Apple M4")
    env = dict(probe.isolated_go_environment(), GOOS="darwin", GOARCH="arm64", GOARM64="v8.0")
    require(probe.command(go, "version", env=env) == prior.VERSION, "use the pinned Go toolchain")
    records = fixed.manifests(builds, verify_binaries=True)
    require(fixed.manifests(measured) == records, "fixed-run build manifests differ")
    fixed_run = fixed.score(measured)
    canonical = measured / "snapshots"
    cells = list(fixed.cells())
    for name, sessions, _, _, _, _, digest in cells:
        require(probe.sha(canonical / f"{sessions}-{fixed.PREFIX}.bin") == digest,
                f"wrong {name} canonical snapshot bytes")

    out.mkdir()
    initial = probe.memory()
    memory = []

    def observe_memory():
        observation = probe.memory()
        fixed.check_memory(observation, initial)
        memory.append(observation["free_percent"])

    results = {name: dict(snapshot_sha256=digest, signature=signature, arms={})
               for name, _, _, _, signature, _, digest in cells}
    diagnostics = {}
    pids = set()
    with TemporaryDirectory(dir=out) as staged:
        prior.stage(snapshot, Path(staged), prior.MODEL["files"])
        env.update(MONOLITH_RESIDENT_MODEL=staged, MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS),
                   MONOLITH_FIXED_SNAPSHOTS=str(canonical))
        for arm, record in records.items():
            binary = out / f"{arm}-resident"
            sources = build_probe(arm, record, binary, go, env)
            digest = probe.sha(binary)
            require(digest != record["binary_sha256"], "probe matched the ordinary binary")
            with ExitStack() as cleanup:
                log = cleanup.enter_context((out / f"{arm}-resident.log").open("xb"))
                child = prior.Resident(binary, env, log)
                cleanup.callback(child.stop)
                ready = child.receive(240)
                require(ready["pid"] == child.proc.pid, "diagnostic resident PID mismatch")
                fixed.check_ready(ready, pids)
                observe_memory()
                for name, sessions, _, endpoint, signature, _, canonical_hash in cells:
                    load = child.request("load", sessions=sessions, prefix=fixed.PREFIX, ids=signature["ids"])
                    require(load == dict(endpoint=endpoint, file_sha256=canonical_hash),
                            f"wrong {arm} {name} canonical endpoint")
                    sample = child.request("isolated")
                    fixed.check_sample(sample, signature)
                    steps = sample["head_routes"]
                    require(steps == expected_steps(arm, sessions), f"unexpected {arm} {name} head route: {steps}")
                    require(child.request("verify") == endpoint, f"{arm} {name} canonical parent changed")
                    results[name]["arms"][arm] = steps
                    observe_memory()
                require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0,
                        f"unclean {arm} diagnostic exit")
            diagnostics[arm] = dict(revision=record["revision"], measured_binary_sha256=record["binary_sha256"],
                                    diagnostic_binary_sha256=digest, instrumented_sources=sources, resident=ready)
    prior.save(out / "witness.json", dict(
        driver_sha256=probe.sha(Path(__file__)), fixed_journal_sha256=fixed_run["journal_sha256"],
        observations="Projection entry and native call sites observed in separate diagnostic processes",
        min_free_percent=min(initial["free_percent"], *memory), new_swapouts=0,
        diagnostics=diagnostics, cells=results,
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="pinned local Qwen snapshot")
    parser.add_argument("builds", type=Path, help="ordinary fixed-KV build directory")
    parser.add_argument("measured", type=Path, help="completed fixed-KV run directory")
    parser.add_argument("out", type=Path, help="new diagnostic output directory")
    parser.add_argument("--go", default="go", help="pinned Go executable")
    args = parser.parse_args()
    go = str(Path(args.go).resolve()) if "/" in args.go else args.go
    run(args.snapshot.resolve(), args.builds.resolve(), args.measured.resolve(), args.out.resolve(), go)


if __name__ == "__main__":
    main()
