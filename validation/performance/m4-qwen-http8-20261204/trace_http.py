#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Collect or replay one private, traced A/B HTTP8 diagnostic pair."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import platform
import re
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Barrier
import time

DEFAULT_STUDY = Path(__file__).resolve().parent
LENGTHS, SESSION_COUNTS, TOKENS = (128, 1024, 4096), (1, 2), 8
EVENT = re.compile(r"M=-?\d+ P=-?\d+ G=(-?\d+) (\w+) Time=(\d+) (.*)")
TASK = re.compile(r'ID=(\d+) Parent=\d+ Type="monolith\.request"')
REGION = re.compile(r'Task=0 Type="monolith\.batch"')
LOG = re.compile(r'Task=(\d+) Category="(batch|lifecycle)" Message="([^"]*)"')
BATCH_BEGIN = re.compile(r"(\d+) begin rows=(\d+)")
BATCH_DONE = re.compile(r"(\d+) compute_done")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    checksum = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def json_digest(value):
    body = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return sha256(body).hexdigest()


def write_json(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, separators=(",", ":"), allow_nan=False)
        stream.write("\n")


def load_study(path):
    spec = importlib.util.spec_from_file_location("stream8", path / "stream8.py")
    study = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(study)
    require(study.COUNT == TOKENS, "unexpected completion length")
    return study


def parse_events(lines):
    """Read pinned Go 1.27.1 'trace -d=parsed' text, ignoring scheduler noise."""
    tasks, ticks = {}, {}
    pending = {}
    active = None
    actor = None
    for line in lines:
        event = EVENT.fullmatch(line.rstrip("\n"))
        if event is None:
            continue
        g, kind, stamp, details = event.groups()
        g, stamp = int(g), int(stamp)
        if kind in ("TaskBegin", "TaskEnd"):
            task = TASK.fullmatch(details)
            if task is None:
                continue
            key = int(task[1])
            if kind == "TaskBegin":
                require(key not in tasks, "duplicate request task")
                tasks[key] = {"start": stamp}
            else:
                require(key in tasks and "end" not in tasks[key], "unmatched request end")
                tasks[key]["end"] = stamp
        elif kind in ("RegionBegin", "RegionEnd") and REGION.fullmatch(details):
            if actor is None:
                actor = g
            require(actor == g, "batch moved to a different engine actor")
            if kind == "RegionBegin":
                require(active is None and pending, "batch region without begin logs")
                tick_ids = {value[0] for value in pending.values()}
                require(len(tick_ids) == 1, "multiple tick IDs before one batch")
                tick, = tick_ids
                require(tick == len(ticks) + 1, "nonconsecutive trace tick")
                active = tick
                ticks[tick] = dict(start=stamp, rows={k: value[1] for k, value in pending.items()},
                                   done=set())
                pending.clear()
            else:
                require(active is not None, "unmatched batch region end")
                batch = ticks[active]
                require(stamp > batch["start"], "nonpositive batch duration")
                batch["end"] = stamp
                active = None
        elif kind == "Log":
            log = LOG.fullmatch(details)
            if log is None:
                continue
            key, category, message = int(log[1]), log[2], log[3]
            require(key in tasks, "annotation for an unknown request task")
            if category == "lifecycle":
                require(message not in tasks[key], f"duplicate lifecycle marker {message}")
                tasks[key][message] = stamp
                continue
            require(actor is None or actor == g, "batch annotation outside engine actor")
            begin, done = BATCH_BEGIN.fullmatch(message), BATCH_DONE.fullmatch(message)
            if begin is not None:
                tick, rows = map(int, begin.groups())
                require(active is None and key not in pending and 1 <= rows <= 32,
                        "invalid batch begin")
                pending[key] = tick, rows
            elif done is not None:
                batch = ticks.get(int(done[1]))
                require(batch is not None and batch.get("end", stamp+1) <= stamp and
                        key in batch["rows"] and key not in batch["done"], "invalid compute_done")
                batch["done"].add(key)
            else:
                raise ValueError(f"unknown batch annotation {message!r}")
    require(ticks and tasks and not pending and active is None, "missing or incomplete batch trace")
    require(all(batch["done"] == batch["rows"].keys() for batch in ticks.values()),
            "batch completion membership mismatch")
    return tasks, ticks


def decode_trace(go, trace, env):
    with TemporaryFile() as errors:
        with subprocess.Popen([go, "tool", "trace", "-d=parsed", trace], env=env,
                              stdout=subprocess.PIPE, stderr=errors, text=True) as process:
            try:
                parsed = parse_events(process.stdout)
            except ValueError as error:
                process.kill()
                process.wait()
                errors.seek(0)
                raise ValueError(f"{trace.name}: {error} {errors.read(4096).decode(errors='replace')}") from error
            if process.wait() != 0:
                errors.seek(0)
                raise ValueError(f"{trace.name}: Go trace parser failed: {errors.read(4096).decode(errors='replace')}")
    return parsed


def check_group(study, row):
    """Validate ordinary SSE responses without assuming the scheduler paired them."""
    length, sessions = row["length"], row["sessions"]
    before, after = (study.http.check_idle(row[key]) for key in ("before", "after"))
    expected = dict(submitted=sessions, completed=sessions, released=sessions,
                    generated_tokens=sessions*TOKENS, input_tokens=sessions*length)
    require(all(after[key]-before[key] == delta for key, delta in expected.items()), "unexpected engine work")
    minimum = (length+31)//32 + TOKENS-1
    require(minimum <= after["ticks"]-before["ticks"] <= minimum*sessions and after["peak_tick_tokens"] <= 64,
            "unexpected tick count or token budget")
    responses = row["responses"]
    require(len(responses) == sessions, "wrong session count")
    for client, response in enumerate(responses):
        stamps = response["token_ns"]
        require(response["session"] == client and response["payload_sha256"] == study.http.workload_hash(length, client)
                and type(response["heartbeats"]) is int and response["heartbeats"] >= 0
                and len(stamps) == TOKENS and response["first"] == stamps[0]
                and all(type(value) is int for value in [response["begin"], *stamps, response["end"]])
                and 0 < response["begin"] < stamps[0] and stamps[-1] < response["end"]
                and all(left < right for left, right in zip(stamps, stamps[1:])), "invalid request or event clocks")
        study.check_response(response["tokens"], response["done"], length, client)
    require(max(r["begin"] for r in responses) < min(r["first"] for r in responses),
            "requests did not overlap")


def trace_group(tasks, ticks, row):
    first = row["before"]["stats"]["ticks"] + 1
    last = row["after"]["stats"]["ticks"]
    selected = {tick: ticks[tick] for tick in range(first, last + 1)}
    membership = defaultdict(list)
    for tick, batch in selected.items():
        for task_id, rows in batch["rows"].items():
            membership[task_id].append((tick, rows))
    require(len(membership) == row["sessions"], "wrong number of traced request tasks")
    phase = {}
    requests = []
    for task_id, batch_rows in sorted(membership.items()):
        task = tasks[task_id]
        marks = [task[name] for name in
                 ("start", "enqueue", "admitted", "terminal:completed", "released", "end")]
        require(marks == sorted(set(marks)), "invalid request lifecycle times")
        require(set(task) == {"start", "end", "enqueue", "admitted", "terminal:completed", "released"},
                "unexpected request lifecycle markers")
        ids = [tick for tick, _ in batch_rows]
        require(ids == list(range(ids[0], ids[-1]+1)), "active request skipped an engine tick")
        require(task["admitted"] < ticks[ids[0]]["start"] < ticks[ids[-1]]["end"] < task["released"],
                "batch occurred outside the request lifecycle")
        prompt_left = row["length"]
        token_ticks = []
        for tick, rows in batch_rows:
            require(prompt_left >= rows or (prompt_left == 0 and rows == 1), "invalid prompt/decode rows")
            phase[task_id, tick] = "prefill" if prompt_left else "decode"
            prompt_left = max(prompt_left - rows, 0)
            if prompt_left == 0:
                token_ticks.append(tick)
        require(len(token_ticks) == TOKENS, "did not trace one prefill endpoint plus seven decode ticks")
        steps = []
        previous_end = None
        for ordinal, tick in enumerate(token_ticks, start=1):
            batch = ticks[tick]
            step = dict(token=ordinal, tick=tick, compute_start_ns=batch["start"],
                        compute_end_ns=batch["end"], joined_ns=batch["end"]-batch["start"],
                        active_tasks=sorted(batch["rows"]))
            if previous_end is not None:
                step["since_previous_compute_end_ns"] = batch["start"]-previous_end
                require(step["since_previous_compute_end_ns"] >= 0, "overlapping joined batches")
            steps.append(step)
            previous_end = batch["end"]
        prompt_ticks = [tick for tick in ids if phase[task_id, tick] == "prefill"]
        prompt_joined = sum(ticks[tick]["end"]-ticks[tick]["start"] for tick in prompt_ticks)
        requests.append(dict(task_id=task_id, enqueue_ns=task["enqueue"], admit_ns=task["admitted"],
                             admission_ns=task["admitted"]-task["enqueue"], released_ns=task["released"],
                             prompt_ticks=len(prompt_ticks), prompt_joined_ns=prompt_joined, steps=steps))

    for request in requests:
        for step in request["steps"]:
            step["decoding_tasks"] = [
                member for member in step["active_tasks"] if phase[member, step["tick"]] == "decode"
            ]
    return requests


def group_comparison(row, requests):
    sessions = row["sessions"]
    clients = [[right-left for left, right in zip(r["token_ns"], r["token_ns"][1:])]
               for r in row["responses"]]
    compute = [[step["joined_ns"] for step in request["steps"][1:]] for request in requests]
    steps = []
    for index in range(TOKENS-1):
        arrivals = [client[index] for client in clients]
        model = [request[index] for request in compute]
        task_steps = [request["steps"][index+1] for request in requests]
        paired = [len(step["decoding_tasks"]) == 2 for step in task_steps]
        steps.append(dict(token=index+2, client_gap_ns=arrivals, task_joined_ns=model,
                          paired_decode_by_task=paired,
                          same_tick_for_both_tasks=(task_steps[0]["tick"] == task_steps[1]["tick"]
                                                    if sessions == 2 else None),
                          client_outside_joined_bounds_ns=[
                              [arrival-max(model), arrival-min(model)] for arrival in arrivals
                          ],
                          cohort_mean_outside_joined_ns=(sum(arrivals)-sum(model))/sessions))
    windows = {}
    for name, count in (("tokens_2_to_4", 3), ("first_to_eighth", TOKENS-1)):
        arrival = [sum(client[:count]) for client in clients]
        model = [sum(request[:count]) for request in compute]
        windows[name] = dict(client_ns=arrival, task_joined_ns=model, mean_client_ns=sum(arrival)/sessions,
                             slowest_client_ns=max(arrival), mean_joined_ns=sum(model)/sessions,
                             client_outside_joined_bounds_ns=[
                                 [client-max(model), client-min(model)] for client in arrival
                             ],
                             mean_outside_joined_ns=(sum(arrival)-sum(model))/sessions)
    arrival = [response["first"]-response["begin"] for response in row["responses"]]
    model = [request["prompt_joined_ns"] for request in requests]
    admission = [request["admission_ns"] for request in requests]
    accounted = [joined+queued for joined, queued in zip(model, admission)]
    windows["ttft"] = dict(client_ns=arrival, task_joined_ns=model, task_admission_ns=admission,
                           mean_client_ns=sum(arrival)/sessions, slowest_client_ns=max(arrival),
                           mean_joined_ns=sum(model)/sessions, mean_admission_ns=sum(admission)/sessions,
                           mean_outside_joined_ns=(sum(arrival)-sum(model))/sessions,
                           client_outside_joined_bounds_ns=[
                               [value-max(model), value-min(model)] for value in arrival
                           ],
                           mean_outside_joined_and_admission_ns=(sum(arrival)-sum(accounted))/sessions,
                           client_outside_joined_and_admission_bounds_ns=[
                               [value-max(accounted), value-min(accounted)] for value in arrival
                           ])
    return dict(per_token=steps, windows=windows, requests=requests)


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def score(out, study, go, env):
    freeze = json.loads((out / "freeze.json").read_bytes())
    require(freeze["study"] == study.freeze_expected(), "ordinary study freeze changed")
    rows = read_jsonl(out / "http.jsonl")
    order = freeze["order"]
    length, sessions = freeze["length"], freeze["sessions"]
    require(order in ("AB", "BA"), "invalid trace collection order")
    require(type(length) is int and length in LENGTHS and type(sessions) is int and sessions in SESSION_COUNTS,
            "invalid trace collection cell")
    expected_events = [("start", None), *(("ready", arm) for arm in order),
                       *(("warm", arm) for arm in "AB"), *(("timed", arm) for arm in order),
                       *(("stopped", arm) for arm in reversed(order)), ("complete", None)]
    require([(row["event"], row.get("arm")) for row in rows] == expected_events,
            "incomplete or reordered traced collection")
    require(rows[0]["freeze_sha256"] == digest(out / "freeze.json"), "freeze digest differs")
    require(rows[-1]["go"] == freeze["go"], "collection Go tool differs")
    require(subprocess.check_output([go, "version"], env=env, text=True).strip() == freeze["go"],
            "trace parser Go version differs")
    samples = [rows[0]["initial"], *(row["memory"] for row in rows)]
    require(all(30 <= sample["free_percent"] <= 100 and
                sample["swapouts"] == samples[0]["swapouts"] for sample in samples),
            "memory guard failed")
    traced, parity = {}, {}
    for arm in "AB":
        trace = out / f"{arm}.trace"
        require(digest(trace) == rows[-1]["trace_sha256"][arm], "trace digest differs")
        tasks, ticks = decode_trace(go, trace, env)
        warm, timed = (next(row for row in rows if row["event"] == stage and row["arm"] == arm)
                       for stage in ("warm", "timed"))
        by_arm = [row for row in rows if row.get("arm") == arm]
        require(by_arm[0]["health"] == warm["before"] and warm["after"] == timed["before"] and
                timed["after"] == by_arm[-1]["health"] and by_arm[-1]["code"] == 0 and
                len({row["pid"] for row in by_arm}) == 1 and
                len(ticks) == timed["after"]["stats"]["ticks"] and len(tasks) == 1+sessions,
                "trace does not cover the complete resident")
        require((warm["length"], warm["sessions"], timed["length"], timed["sessions"]) == (8, 1, length, sessions),
                "unexpected traced requests")
        for row in (warm, timed):
            check_group(study, row)
            for response in row["responses"]:
                key = f"{row['length']}:{response['session']}"
                result = {name: response[name] for name in ("tokens", "done")}
                require(parity.setdefault(key, result) == result, "outputs differ across the traced pair")
                if key in freeze["primary_outputs"]:
                    require(result == freeze["primary_outputs"][key], "traced output differs from primary")
        trace_group(tasks, ticks, warm)
        traced[arm] = group_comparison(timed, trace_group(tasks, ticks, timed))
    summary = {}
    for window in traced["A"]["windows"]:
        a, b = (traced[arm]["windows"][window] for arm in "AB")
        summary[window] = {
            metric+"_B_over_A": str(Fraction(b[metric])/Fraction(a[metric]))
            for metric in ("mean_client_ns", "slowest_client_ns", "mean_joined_ns")
        }
        summary[window]["mean_outside_joined_B_minus_A_ns"] = (
            b["mean_outside_joined_ns"]-a["mean_outside_joined_ns"]
        )
        if window == "ttft":
            summary[window]["mean_admission_B_minus_A_ns"] = b["mean_admission_ns"]-a["mean_admission_ns"]
            summary[window]["mean_outside_joined_and_admission_B_minus_A_ns"] = (
                b["mean_outside_joined_and_admission_ns"]-a["mean_outside_joined_and_admission_ns"]
            )
    return dict(kind="diagnostic_traced_pair", order=order, length=length, sessions=sessions, go=freeze["go"],
                task_to_client=("one task and one client" if sessions == 1 else
                                "unobserved; per-task and client arrays have independent order"),
                outside_joined="signed client interval minus joined computation, averaged across requests",
                admission="enqueue marker to admitted marker, including actor admission setup",
                outputs_sha256=json_digest(parity), freeze_sha256=rows[0]["freeze_sha256"],
                journal_sha256=digest(out / "http.jsonl"), trace_sha256=rows[-1]["trace_sha256"],
                executable_sha256={arm: freeze["study"]["arms"][arm]["sha256"] for arm in "AB"},
                primary_sha256=freeze["primary_sha256"], comparisons=summary, arms=traced)


def collect(snapshot, builds, out, study, go, env, order, primary, length, sessions):
    http, probe = study.http, study.probe
    expected = study.freeze_expected()
    http.inputs = study.inputs
    require(http.prepare_freeze(builds) == expected, "ordinary build or collector differs from freeze")
    host = probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    require((platform.system(), platform.machine(), host) == ("Darwin", "arm64", study.P["host"]),
            "requires the frozen M4 host")
    go_version = subprocess.check_output([go, "version"], env=env, text=True).strip()
    require(go_version == http.SPEC["go"], "wrong Go toolchain")
    primary_outputs = json.loads(primary.read_bytes())["outputs"] if primary else {}
    if primary:
        require(all(f"{length}:{client}" in primary_outputs for client in range(sessions)),
                "primary result lacks outputs for the diagnostic cell")
    out.mkdir(mode=0o700)
    write_json(out / "freeze.json", dict(study=expected, go=go_version, order=order, length=length, sessions=sessions,
                                         collector_sha256=digest(Path(__file__)),
                                         primary_sha256=digest(primary) if primary else None,
                                         primary_outputs=primary_outputs))
    with (out / "http.jsonl").open("x", buffering=1) as journal, TemporaryDirectory(dir=out) as tmp:
        initial = probe.memory()

        def emit(event, **fields):
            row = dict(event=event, time_ns=time.monotonic_ns(), memory=probe.memory(), **fields)
            print(json.dumps(row, separators=(",", ":"), allow_nan=False), file=journal)
            require(row["memory"]["free_percent"] >= 30 and row["memory"]["swapouts"] == initial["swapouts"],
                    "memory guard failed")
            return row

        emit("start", freeze_sha256=digest(out / "freeze.json"), initial=initial)
        model = Path(tmp)
        http.stage(snapshot, model, expected["model_files"])
        serve_args = http.SPEC["serve_args"]
        residents = {}
        with ExitStack() as cleanup:
            for arm in order:
                try:
                    http.SPEC["serve_args"] = [*serve_args, "-trace", str(out / f"{arm}.trace")]
                    process, port, health = http.server(cleanup, out, arm, builds / arm / "monolith", model, 0)
                finally:
                    http.SPEC["serve_args"] = serve_args
                residents[arm] = process, port
                emit("ready", arm=arm, pid=process.pid, health=health)
            for event, n, k, measure_order in (("warm", 8, 1, "AB"), ("timed", length, sessions, order)):
                for arm in measure_order:
                    process, port = residents[arm]
                    before = http.health(port)
                    barrier = Barrier(k)
                    with ThreadPoolExecutor(k) as pool:
                        futures = [pool.submit(study.post, port, n, client, barrier) for client in range(k)]
                        failures = [future.exception() for future in futures]
                        if any(failures):
                            emit("failed", arm=arm, length=n, sessions=k, before=before,
                                 responses=[str(err) if err else future.result() for future, err in zip(futures, failures)])
                            raise ValueError("HTTP request failed; partial result retained")
                        responses = [future.result() for future in futures]
                    row = emit(event, arm=arm, pid=process.pid, length=n, sessions=k,
                               before=before, after=http.health(port), responses=responses)
                    check_group(study, row)
                    print(f"diagnostic {arm} {event} {n}x{k} complete", flush=True)
            for arm in reversed(order):
                process, port = residents[arm]
                health = http.health(port)
                code = http.stop(process)
                emit("stopped", arm=arm, pid=process.pid, health=health, code=code)
                require(code == 0, "unclean traced server exit")
        emit("complete", go=go_version,
             trace_sha256={arm: digest(out / f"{arm}.trace") for arm in "AB"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="collect both traced arms, then write result.json")
    run.add_argument("snapshot", type=Path)
    run.add_argument("builds", type=Path)
    run.add_argument("--order", choices=("AB", "BA"), default="AB")
    run.add_argument("--length", type=int, choices=LENGTHS, default=4096)
    run.add_argument("--sessions", type=int, choices=SESSION_COUNTS, default=2)
    run.add_argument("--primary", type=Path)
    replay = sub.add_parser("score", help="replay private traces and journal to stdout")
    for command in (run, replay):
        command.add_argument("out", type=Path)
        command.add_argument("--study", type=Path, default=DEFAULT_STUDY)
        command.add_argument("--go", default="go")
    args = parser.parse_args()
    out = args.out.resolve()
    study = load_study(args.study.resolve())
    env = study.probe.isolated_go_environment()
    if args.command == "run":
        collect(args.snapshot.resolve(), args.builds.resolve(), out, study, args.go, env, args.order, args.primary,
                args.length, args.sessions)
    result = score(out, study, args.go, env)
    if args.command == "run":
        write_json(out / "result.json", result)
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
