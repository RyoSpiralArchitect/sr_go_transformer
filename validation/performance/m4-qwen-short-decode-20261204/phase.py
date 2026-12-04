#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Joined-phase runtime trace for the 1024-token, one-client HTTP8 cell."""

import argparse
from contextlib import ExitStack
import difflib
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
import platform
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from threading import Barrier
import time

HERE = Path(__file__).resolve().parent
DEFAULT_STUDY = HERE.parent / "m4-qwen-http8-20261204"
MONOLITH = "cmd/monolith/monolith.go"
PROMPT, LAYERS, TOKENS = 1024, 24, 8
LAYER_PHASES = ("qkv", "kv_prepare", "attention", "attention_output", "ffn")
PHASES = (*LAYER_PHASES, "output_head", "normalization_and_other")
EXPECTED_SEQUENCE = LAYER_PHASES * LAYERS + ("output_head",)
TRACE_PHASE = re.compile(r'Task=0 Type="monolith\.short_decode\.([a-z_]+)"')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load_trace(path):
    spec = importlib.util.spec_from_file_location("http8_trace", path / "trace_http.py")
    trace = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trace)
    return trace


def replace_one(body, old, new):
    require(body.count(old) == 1, f"missing or ambiguous Go overlay anchor: {old!r}")
    return body.replace(old, new, 1)


def replace_in_function(source, start, end, edits):
    begin, stop = source.index(start), source.index(end, source.index(start))
    body = source[begin:stop]
    for old, new in edits:
        body = replace_one(body, old, new)
    return source[:begin] + body + source[stop:]


def start(name, indent, declaration=False):
    op = ":=" if declaration else "="
    return f'{indent}phaseRegion {op} startShortDecodePhase(ctx, w.shortDecodePhaseTrace, "monolith.short_decode.{name}")\n'


def instrument(source):
    marker = "type decodeWorkspace struct {\n"
    source = replace_one(source, marker, marker + "\tshortDecodePhaseTrace bool\n\n")
    helper = '''// Private HTTP8 diagnostics. Region boundaries bracket actor work and kernel joins.
func startShortDecodePhase(ctx context.Context, enabled bool, name string) *trace.Region {
	if !enabled {
		return nil
	}
	return trace.StartRegion(ctx, name)
}

func endShortDecodePhase(region *trace.Region) {
	if region != nil {
		region.End()
	}
}

'''
    marker = "// A nil selection preserves the public all-session logits contract."
    source = replace_one(source, marker, helper + marker)
    qkv = "\t\t// Q, K and V share the same two input rows."
    kv_prepare = "\t\tif b.QNorm != nil {\n\t\t\t// OLMo 2"
    cache_error = "\t\t\t\tregion.End()\n"
    attention = "\t\tw.attend(executor, c, l, n, attention)\n"
    attention_out = "\t\tif compactAttentionBatch && fourOutputAttentionWeight(b.O, d)"
    post_attention_out = "\t\taddBias(w.Q, b.OB)\n"
    ffn = "\t\tif compactFFNBatch {\n\t\t\tlinearDecodeFFN(executor, w.G, input, b.Gate"
    post_ffn = "\t\taddBias(w.Q, b.DownB)\n"
    output_head = "\t\tlinearHeadInto(executor, w.Logits[:heads*c.Vocab], w.N[:heads*d], head, heads)\n"
    end_phase = "\t\tendShortDecodePhase(phaseRegion)\n"
    source = replace_in_function(source, "func (m *Model) prefillSelected(", "func (m *Model) Step(", (
        (qkv, start("qkv", "\t\t", True) + qkv),
        (kv_prepare, end_phase + start("kv_prepare", "\t\t") + kv_prepare),
        (cache_error, "\t\t\t\tendShortDecodePhase(phaseRegion)\n" + cache_error),
        (attention, end_phase + start("attention", "\t\t") + attention + end_phase),
        (attention_out, start("attention_output", "\t\t") + attention_out),
        (post_attention_out, end_phase + post_attention_out),
        (ffn, start("ffn", "\t\t") + ffn),
        (post_ffn, end_phase + post_ffn),
        (output_head, start("output_head", "\t\t", True) + output_head + end_phase),
    ))
    entry = '\t\ttrace.WithRegion(e.ctx, "monolith.batch", func() {\n'
    finish = "\t\te.stats.WorkspaceFloatBytes.Store(workspace.floatBytes())\n"
    scope = (
        "\t\tworkspace.shortDecodePhaseTrace = trace.IsEnabled() && n == 1 && total == 1 &&\n"
        f"\t\t\tlen(sessions[0].Request.IDs) == {PROMPT} && sessions[0].Cursor == {PROMPT} && len(sessions[0].Output) > 0\n"
    )
    return replace_in_function(source, "func (e *Engine) run() {", "func writeJSON(", (
        (entry, scope + entry),
        (finish, "\t\tworkspace.shortDecodePhaseTrace = false\n" + finish),
    ))


def sha(body):
    return sha256(body).hexdigest()


def original_sources(repo, expected):
    proc = subprocess.Popen(
        ["git", "archive", expected["revision"], "--", "cmd/monolith", "go.mod", "go.sum"],
        cwd=repo, stdout=subprocess.PIPE,
    )
    with proc, tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
        files = {
            member.name: archive.extractfile(member).read()
            for member in archive
            if member.isfile() and not member.name.endswith("_test.go")
        }
    require(proc.returncode == 0, "git archive failed")
    require({name: sha(body) for name, body in files.items()} == expected["sources"],
            f"historical source digest mismatch at {expected['revision']}")
    return files


def expected_overlay(repo, expected):
    original = original_sources(repo, expected)
    before = original[MONOLITH].decode()
    after = instrument(before)
    patch = "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"a/{MONOLITH}", tofile=f"b/{MONOLITH}",
    )).encode()
    return {**original, MONOLITH: after.encode()}, patch


def source_record(ordinary, files, patch):
    return {
        "base_revision": ordinary["revision"],
        "base_manifest": ordinary,
        "sources": {name: sha(body) for name, body in files.items()},
        "phase_patch_sha256": sha(patch),
    }


def stage(repo, ordinary, builds, trace):
    builds.mkdir(mode=0o700)
    for arm in "AB":
        files, patch = expected_overlay(repo, ordinary[arm])
        base = builds / arm
        for name, body in files.items():
            path = base / "src" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        (base / "phase.patch").write_bytes(patch)
        trace.write_json(base / "source.json", source_record(ordinary[arm], files, patch))


def checked_source(repo, arm_dir, expected):
    files, patch = expected_overlay(repo, expected)
    record = source_record(expected, files, patch)
    require(json.loads((arm_dir / "source.json").read_bytes()) == record, "staged source record differs")
    require((arm_dir / "phase.patch").read_bytes() == patch, "staged phase patch differs")
    seen = {str(path.relative_to(arm_dir / "src")) for path in (arm_dir / "src").rglob("*") if path.is_file()}
    require(seen == files.keys(), "unexpected staged source files")
    require(all((arm_dir / "src" / name).read_bytes() == body for name, body in files.items()),
            "staged source differs")
    return record


def build(repo, ordinary, builds, trace, go, env):
    version = subprocess.check_output([go, "version"], text=True, env=env).strip()
    for arm in "AB":
        arm_dir = builds / arm
        record = checked_source(repo, arm_dir, ordinary[arm])
        require(version == ordinary[arm]["go"], "Go toolchain differs")
        binary = arm_dir / "monolith"
        build_path = arm_dir / "build.json"
        require(not binary.exists() and not build_path.exists(), f"{arm}: existing diagnostic build")
        flags = ["-trimpath", "-buildvcs=false"]
        subprocess.run(
            [go, "build", *flags, "-o", binary, "./cmd/monolith"],
            cwd=arm_dir / "src", env=env, check=True,
        )
        trace.write_json(build_path, dict(record, revision=ordinary[arm]["revision"], go=version,
                                          build_flags=flags, sha256=trace.digest(binary)))


def checked_builds(repo, ordinary, builds, trace):
    measured = {}
    for arm in "AB":
        arm_dir = builds / arm
        source = checked_source(repo, arm_dir, ordinary[arm])
        record = json.loads((arm_dir / "build.json").read_bytes())
        expected = dict(source, revision=ordinary[arm]["revision"], go=ordinary[arm]["go"],
                        build_flags=["-trimpath", "-buildvcs=false"], sha256=trace.digest(arm_dir / "monolith"))
        require(record == expected, f"diagnostic build record differs for {arm}")
        require(record["sha256"] != ordinary[arm]["sha256"], f"{arm} matches the uninstrumented executable")
        measured[arm] = record
    require(measured["A"]["sha256"] != measured["B"]["sha256"], "identical diagnostic binaries")
    return measured

def phase_events(lines, trace, splits):
    """Forward parsed Go trace lines while validating disjoint actor phases."""
    batch_start = actor = pending = layer = None
    layer_index = -1
    intervals = []
    for line in lines:
        if "monolith." in line:
            event = trace.EVENT.fullmatch(line.rstrip("\n"))
            if event is not None and event[2] in ("RegionBegin", "RegionEnd"):
                goroutine, kind, time_ns, detail = event.groups()
                stamp = int(time_ns)
                begin = kind == "RegionBegin"
                phase = TRACE_PHASE.fullmatch(detail)
                if trace.REGION.fullmatch(detail):
                    if begin:
                        require(batch_start is None, "nested model batch")
                        batch_start, actor = stamp, goroutine
                        layer_index = -1
                    else:
                        require(goroutine == actor and pending is None and layer is None,
                                "unfinished model phase or wrong batch actor")
                        if intervals:
                            require(tuple(interval["phase"] for interval in intervals) == EXPECTED_SEQUENCE,
                                    "incomplete or misordered decode phases")
                            require(layer_index == LAYERS - 1, "unexpected number of model layers")
                            require(batch_start not in splits, "duplicate phase batch timestamp")
                            splits[batch_start] = intervals
                            intervals = []
                        batch_start = actor = None
                elif detail == 'Task=0 Type="monolith.prefill_layer"' and goroutine == actor:
                    require(batch_start is not None and pending is None, "invalid layer boundary")
                    if begin:
                        require(layer is None, "nested model layer")
                        layer = stamp
                        layer_index += 1
                    else:
                        require(layer is not None and stamp > layer, "unmatched model layer end")
                        layer = None
                elif phase:
                    name = phase[1]
                    require(batch_start is not None and goroutine == actor,
                            "phase outside its joined model batch")
                    if begin:
                        index = len(intervals)
                        require(pending is None and index < len(EXPECTED_SEQUENCE) and
                                name == EXPECTED_SEQUENCE[index],
                                f"unexpected decode phase {name}")
                        if name == "output_head":
                            require(layer is None and layer_index == LAYERS - 1, "head inside a model layer")
                        else:
                            require(layer is not None and layer_index == index // len(LAYER_PHASES),
                                    "decode phase outside its model layer")
                        require(stamp >= (intervals[-1]["end_ns"] if intervals else batch_start),
                                "overlapping model phases")
                        pending = name, stamp
                    else:
                        require(pending is not None and pending[0] == name and stamp > pending[1],
                                "unmatched or nonpositive decode phase")
                        intervals.append(dict(phase=name, layer=layer_index if layer is not None else None,
                                              start_ns=pending[1], end_ns=stamp))
                        pending = None
        yield line
    require(batch_start is None and pending is None and layer is None, "incomplete decode phase trace")


def decode_trace(trace, go, path, env):
    splits = {}
    base_parse = trace.parse_events
    trace.parse_events = lambda lines: base_parse(phase_events(lines, trace, splits))
    try:
        tasks, ticks = trace.decode_trace(go, path, env)
    finally:
        trace.parse_events = base_parse
    return tasks, ticks, splits


def step_splits(request, ticks, splits):
    require(len(request["steps"]) == TOKENS, "target request has the wrong completion length")
    expected = {step["compute_start_ns"] for step in request["steps"][1:]}
    require(splits.keys() == expected, "phase coverage differs from the seven singleton decode ticks")
    details = []
    for step in request["steps"][1:]:
        tick, start, end = (step[key] for key in ("tick", "compute_start_ns", "compute_end_ns"))
        require(ticks[tick]["rows"] == {request["task_id"]: 1} and
                step["decoding_tasks"] == [request["task_id"]], "phase batch is not singleton decode")
        intervals = splits[start]
        require(start <= intervals[0]["start_ns"] < intervals[-1]["end_ns"] <= end,
                "decode phase extends beyond joined computation")
        totals = dict.fromkeys(PHASES, 0)
        for interval in intervals:
            totals[interval["phase"]] += interval["end_ns"] - interval["start_ns"]
        totals["normalization_and_other"] = step["joined_ns"] - sum(totals.values())
        require(totals["normalization_and_other"] >= 0, "phase durations exceed joined model time")
        details.append(dict(token=step["token"], tick=tick, joined_ns=step["joined_ns"],
                            phase_ns=totals, intervals=intervals))
    return details


def expected_events(order, primer):
    return [("start", None), *(("ready", arm) for arm in order),
            *(("warm", arm) for arm in "AB"),
            *((event, arm) for arm in order for event in (("primer", "timed") if primer else ("timed",))),
            *(("stopped", arm) for arm in reversed(order)), ("complete", None)]


def freeze_inputs(study, trace, builds, primary):
    historical = study.freeze_expected()
    primary_outputs = json.loads(primary.read_bytes())["outputs"]
    return dict(
        study=historical,
        diagnostic_builds=builds,
        phase_probe_sha256=trace.digest(Path(__file__)),
        trace_http_sha256=trace.digest(Path(trace.__file__)),
        primary_sha256=trace.digest(primary),
        primary_outputs=primary_outputs,
        length=PROMPT,
        sessions=1,
    )


def collect(trace, study, snapshot, builds, out, inputs, order, primer):
    http, probe = study.http, study.probe
    host = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), host) == ("Darwin", "arm64", study.P["host"]),
            "requires the pinned Apple M4 host")
    freeze = dict(inputs, order=order, primer=primer, go=http.SPEC["go"])
    out.mkdir(mode=0o700)
    freeze_path, journal_path = out / "freeze.json", out / "http.jsonl"
    trace.write_json(freeze_path, freeze)

    with journal_path.open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as folder:
        initial = probe.memory()

        def emit(event, **fields):
            row = dict(event=event, time_ns=time.monotonic_ns(), memory=probe.memory(), **fields)
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=journal)
            require(30 <= row["memory"]["free_percent"] <= 100 and row["memory"]["swapouts"] == initial["swapouts"],
                    "memory guard failed")
            return row

        emit("start", freeze_sha256=trace.digest(freeze_path), initial=initial)
        require(30 <= initial["free_percent"] <= 100, "initial memory guard failed")
        model = Path(folder)
        http.stage(snapshot, model, inputs["study"]["model_files"])
        with ExitStack() as cleanup:
            residents = {}
            serve_args = http.SPEC["serve_args"]
            for event, arm in expected_events(order, primer)[1:-1]:
                if event == "ready":
                    try:
                        http.SPEC["serve_args"] = [*serve_args, "-trace", str(out / f"{arm}.trace")]
                        process, port, health = http.server(cleanup, out, arm, builds / arm / "monolith", model, 0)
                    finally:
                        http.SPEC["serve_args"] = serve_args
                    residents[arm] = process, port
                    emit(event, arm=arm, pid=process.pid, health=health)
                elif event == "stopped":
                    process, port = residents[arm]
                    health = http.health(port)
                    code = http.stop(process)
                    emit(event, arm=arm, pid=process.pid, health=health, code=code)
                    require(code == 0, "unclean traced server exit")
                else:
                    length = {"warm": 8, "primer": primer, "timed": PROMPT}[event]
                    process, port = residents[arm]
                    before = http.health(port)
                    try:
                        response = study.post(port, length, 0, Barrier(1))
                    except (OSError, ValueError) as error:
                        emit("failed", arm=arm, pid=process.pid, stage=event, length=length,
                             sessions=1, before=before, error=str(error))
                        raise
                    row = emit(event, arm=arm, pid=process.pid, length=length, sessions=1,
                               before=before, after=http.health(port), responses=[response])
                    trace.check_group(study, row)
                    require({field: response[field] for field in ("tokens", "done")} ==
                            inputs["primary_outputs"][f"{length}:0"], "stream differs from the historical outputs")
                    print(f"phase diagnostic {arm} {event} {length}x1 complete", flush=True)
        emit("complete", go=freeze["go"],
             trace_sha256={arm: trace.digest(out / f"{arm}.trace") for arm in "AB"})


def score(trace, study, go, env, out, inputs):
    freeze_path, journal_path = out / "freeze.json", out / "http.jsonl"
    frozen = json.loads(freeze_path.read_bytes())
    order, primer, version = (frozen[field] for field in ("order", "primer", "go"))
    require(order in ("AB", "BA") and primer in (None, 128, 4096), "invalid collection schedule")
    require(frozen == dict(inputs, order=order, primer=primer, go=study.http.SPEC["go"]),
            "phase run freeze differs")
    require(subprocess.check_output([go, "version"], text=True, env=env).strip() == version,
            "parser Go toolchain differs")
    journal = trace.read_jsonl(journal_path)
    require([(row["event"], row.get("arm")) for row in journal] == expected_events(order, primer),
            "incomplete or reordered HTTP phase collection")
    require(journal[0]["freeze_sha256"] == trace.digest(freeze_path), "freeze digest differs")
    require(journal[-1]["go"] == version, "collection Go toolchain differs")
    mem = [journal[0]["initial"], *(row["memory"] for row in journal)]
    require(all(30 <= sample["free_percent"] <= 100 and sample["swapouts"] == mem[0]["swapouts"]
                for sample in mem), "memory guard failed")
    clocks = [row["time_ns"] for row in journal]
    require(clocks == sorted(set(clocks)), "journal clocks are out of order")
    arms = {}
    for arm in "AB":
        path = out / f"{arm}.trace"
        require(trace.digest(path) == journal[-1]["trace_sha256"][arm], "phase trace digest differs")
        tasks, ticks, splits = decode_trace(trace, go, path, env)
        records = [row for row in journal if row.get("arm") == arm]
        require(len({row["pid"] for row in records}) == 1, "resident PID differs")
        require(records[-1]["code"] == 0, "unclean traced server exit")
        predecessor = records[0]["health"]
        for row in records[1:-1]:
            length = {"warm": 8, "primer": primer, "timed": PROMPT}[row["event"]]
            require(row["before"] == predecessor and (row["length"], row["sessions"]) == (length, 1),
                    "unexpected request or discontinuous resident health")
            trace.check_group(study, row)
            response, = row["responses"]
            require({field: response[field] for field in ("tokens", "done")} ==
                    inputs["primary_outputs"][f"{length}:0"], "stream differs from the historical outputs")
            requests = trace.trace_group(tasks, ticks, row)
            predecessor = row["after"]
        require(predecessor == records[-1]["health"] and len(ticks) == predecessor["stats"]["ticks"] and
                len(tasks) == len(records) - 2, "trace does not cover the complete resident")
        request, = requests
        arms[arm] = trace.group_comparison(records[-2], requests)
        arms[arm]["model_phases"] = step_splits(request, ticks, splits)

    windows = {}
    for window, count in (("tokens_2_to_4", 3), ("tokens_2_to_8", 7)):
        sums = {arm: {phase: sum(step["phase_ns"][phase] for step in arms[arm]["model_phases"][:count])
                      for phase in PHASES} for arm in "AB"}
        a, b = (sum(sums[arm].values()) for arm in "AB")
        windows[window] = dict(
            phase_ns=sums,
            phase_B_minus_A_ns={phase: sums["B"][phase] - sums["A"][phase] for phase in PHASES},
            joined_ns={"A": a, "B": b}, joined_B_over_A=str(Fraction(b, a)),
        )
    return dict(
        kind="instrumented_singleton_http8_diagnostic",
        order=order, primer=primer, length=PROMPT, sessions=1, go=version,
        exact_stream_parity=True, timing_is_instrumented=True,
        scope="tokens 2 through 8; actor wall time including joined workers, scheduling and trace overhead",
        ffn="Gate, Up, activation and Down",
        normalization_and_other="joined model time outside the explicit regions, including normalization, embedding, residuals, validation, copies and trace overhead",
        freeze_sha256=journal[0]["freeze_sha256"], journal_sha256=trace.digest(journal_path),
        trace_sha256=journal[-1]["trace_sha256"], primary_sha256=inputs["primary_sha256"],
        executable_sha256={arm: inputs["diagnostic_builds"][arm]["sha256"] for arm in "AB"},
        windows=windows, arms=arms,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, default=DEFAULT_STUDY)
    parser.add_argument("--go", default="go")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("stage").add_argument("builds", type=Path)
    sub.add_parser("build").add_argument("builds", type=Path)
    run = sub.add_parser("run")
    run.add_argument("snapshot", type=Path)
    run.add_argument("--order", choices=("AB", "BA"), default="AB")
    run.add_argument("--primer", type=int, choices=(128, 4096))
    replay = sub.add_parser("score")
    for command in (run, replay):
        command.add_argument("builds", type=Path)
        command.add_argument("out", type=Path)
        command.add_argument("--primary", type=Path)
    args = parser.parse_args()
    trace = load_trace(args.study.resolve())
    study = trace.load_study(args.study.resolve())
    ordinary = study.freeze_expected()["arms"]
    repo, builds = args.study.resolve().parents[2], args.builds.resolve()
    env = study.probe.isolated_go_environment()
    if args.command == "stage":
        stage(repo, ordinary, builds, trace)
    elif args.command == "build":
        build(repo, ordinary, builds, trace, args.go, env)
    else:
        measured = checked_builds(repo, ordinary, builds, trace)
        primary = (args.primary or args.study / "controls/result.json").resolve()
        inputs = freeze_inputs(study, trace, measured, primary)
        out = args.out.resolve()
        if args.command == "run":
            require(subprocess.check_output([args.go, "version"], text=True, env=env).strip() == study.http.SPEC["go"],
                    "wrong Go toolchain")
            collect(trace, study, args.snapshot.resolve(), builds, out, inputs, args.order, args.primer)
        result = score(trace, study, args.go, env, out, inputs)
        if args.command == "run":
            trace.write_json(out / "result.json", result)
        print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
