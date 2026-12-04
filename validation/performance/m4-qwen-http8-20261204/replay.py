#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Recompute the eight-token HTTP gate from the frozen protocol and journal."""

import argparse
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

import stream8

require = stream8.http.require
REFERENCE_JOURNAL_SHA256 = "748284fb1a6645b24a533119c5c691e0d879fd7e323fda843d298b700d843d40"
MAX_REGRESSION = Fraction(105, 100)
LONG_TTFT_LIMIT = Fraction(98, 100)
PHASE_CELLS = {"long": {(4096, 2)}, "controls": {(128, 1), (1024, 1), (4096, 1)}}
FRESH_COUNTERS = ("ticks", "submitted", "completed", "input_tokens", "generated_tokens", "released")


def timings(response):
    first, *remaining = response["token_ns"]
    eighth = remaining[-1]
    return dict(
        ttft=first - response["begin"],
        first_to_eighth=eighth - first,
        tokens_2_to_4=remaining[2] - first,
        post_to_eighth=eighth - response["begin"],
        **{f"gap_to_{token}": end - start for token, (start, end) in
           enumerate(zip(response["token_ns"], remaining), start=2)},
    )


def assess(pairs, window, metric, limit=None, wins_required=0):
    values = {arm: [] for arm in "AB"}
    for pair in pairs:
        for arm in "AB":
            ns = [client[window] for client in pair[arm]]
            values[arm].append(Fraction(sum(ns), len(ns)) if metric == "mean" else Fraction(max(ns)))
    ratios = [b / a for a, b in zip(values["A"], values["B"])]
    middle = median(ratios)
    wins = sum(ratio < 1 for ratio in ratios)
    result = dict(
        ratios=[str(ratio) for ratio in ratios],
        median_ratio=str(middle),
        median_ratio_display=round(float(middle), 6),
        wins=wins,
        median_ns={arm: str(median(ns)) for arm, ns in values.items()},
    )
    if limit is not None:
        result.update(limit=str(limit), wins_required=wins_required, passed=middle <= limit and wins >= wins_required)
    return result


def summarize_cell(length, sessions, pairs):
    ttft_limit = LONG_TTFT_LIMIT if length == 4096 else MAX_REGRESSION
    wins_required = {(4096, 2): 3, (4096, 1): 2}.get((length, sessions), 0)
    gates = dict(ttft=(ttft_limit, wins_required), first_to_eighth=(MAX_REGRESSION, 0))
    result = {
        window: {metric: assess(pairs, window, metric, *gates.get(window, ())) for metric in ("mean", "slowest")}
        for window in pairs[0]["A"][0]
    }
    result["passed"] = all(result[window][metric]["passed"] for window in gates for metric in ("mean", "slowest"))
    result["pairs"] = [{field: pair[field] for field in ("wave", "launch_order", "measure_order")} for pair in pairs]
    return result


def score_phase(folder, phase):
    require(phase in PHASE_CELLS, "unknown phase")
    historical = stream8.PREVIOUS / "http/http.jsonl"
    require(sha256(historical.read_bytes()).hexdigest() == REFERENCE_JOURNAL_SHA256,
            "historical first-token reference differs from #109")
    freeze_bytes = (folder / "freeze.json").read_bytes()
    require(json.loads(freeze_bytes) == stream8.freeze_expected(), "frozen model, builds, protocol or collector mismatch")
    freeze_hash = sha256(freeze_bytes).hexdigest()
    journal = (folder / "http.jsonl").read_bytes()
    rows = iter(map(json.loads, journal.splitlines()))
    last_ns = 0
    memory = []

    def take(event, **fields):
        nonlocal last_ns
        row = next(rows, None)
        require(isinstance(row, dict) and row.get("event") == event and
                all(type(row.get(key)) is type(value) and row[key] == value for key, value in fields.items()) and
                type(row.get("time_ns")) is int and row["time_ns"] > last_ns,
                f"unexpected event, clock or schedule at {event} {fields}")
        last_ns = row["time_ns"]
        memory.append(row["memory"])
        return row

    start = take("start", phase=phase, freeze=freeze_hash)
    memory.append(start["initial"])
    pids, outputs, ordered = set(), {}, []
    observations = defaultdict(list)
    for wave, launch_order, measure_order, cells in stream8.schedule(phase):
        live, latest = {}, {}
        for arm in launch_order:
            row = take("ready", wave=wave, arm=arm)
            stats = stream8.http.check_idle(row["health"])
            require(all(stats[key] == 0 for key in FRESH_COUNTERS) and
                    type(row["pid"]) is int and row["pid"] > 0 and row["pid"] not in pids,
                    "server not fresh")
            pids.add(row["pid"])
            live[arm] = row["pid"]
            latest[arm] = row["health"]

        for event, n, k, order in [("warm", 8, 1, "AB"), *(("timed", n, k, measure_order) for n, k in cells)]:
            pair = dict(wave=wave, launch_order=launch_order, measure_order=measure_order)
            for arm in order:
                earliest = last_ns
                row = take(event, wave=wave, arm=arm, length=n, sessions=k, pid=live[arm])
                require(row["before"] == latest[arm], "server counters changed outside request group")
                stream8.check_group(row)
                require(all(
                    type(response[field]) is int
                    for response in row["responses"] for field in ("session", "first")
                ) and all(
                    type(response["done"][field]) is int
                    for response in row["responses"] for field in ("prompt_tokens", "completion_tokens")
                ) and all(
                    type(token) is int
                    for response in row["responses"] for token in response["done"]["token_ids"]
                ), "response identifiers and counts must be integers")
                require(all(earliest < response["begin"] < response["end"] <= row["time_ns"]
                            for response in row["responses"]), "request group overlaps earlier events")
                latest[arm] = row["after"]
                for response in row["responses"]:
                    result = {field: response[field] for field in ("tokens", "done")}
                    key = f"{n}:{response['session']}"
                    require(result == outputs.setdefault(key, result), "streamed or terminal response mismatch")
                if event == "timed":
                    pair[arm] = [timings(response) for response in row["responses"]]
                    ticks = row["after"]["stats"]["ticks"] - row["before"]["stats"]["ticks"]
                    ordered.append(dict(wave=wave, launch_order=launch_order, measure_order=measure_order,
                                        arm=arm, length=n, sessions=k, ticks=ticks, client_ns=pair[arm]))
            if event == "timed":
                observations[n, k].append(pair)

        for arm in reversed(launch_order):
            row = take("stopped", wave=wave, arm=arm, pid=live[arm], code=0)
            require(row["health"] == latest[arm], "server counters changed before shutdown")

    complete = take("complete")
    require(next(rows, None) is None, "unexpected events after completion")
    require(all(type(sample["free_percent"]) is int and 30 <= sample["free_percent"] <= 100 and
                type(sample["swapouts"]) is int and sample["swapouts"] >= 0 and
                sample["swapouts"] == start["initial"]["swapouts"] for sample in memory), "memory guard failed")
    require(observations.keys() == PHASE_CELLS[phase], "unexpected timed cells")
    cells = {f"{n}x{k}": summarize_cell(n, k, pairs) for (n, k), pairs in observations.items()}
    return dict(
        phase=phase, passed=all(cell["passed"] for cell in cells.values()), parity=True,
        cells=cells, ordered=ordered, outputs=outputs,
        min_free_percent=min(sample["free_percent"] for sample in memory), new_swapouts=0,
        start_ns=start["time_ns"], complete_ns=complete["time_ns"],
        freeze_sha256=freeze_hash, journal_sha256=sha256(journal).hexdigest(),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("phase", choices=tuple(PHASE_CELLS))
    args = parser.parse_args()
    print(json.dumps(score_phase(args.folder, args.phase), indent=2))
