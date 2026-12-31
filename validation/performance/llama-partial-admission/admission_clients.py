# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Serve the two admission variants with coalescing on, using the existing SSE client."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys

import admission_check as policy
import stagger
from stagger import require
from paired import clients
from verify_actor import PAGE

HERE = Path(__file__).resolve().parent
INPUTS = "29d00c2e0dc4ab849fce07da16aa84dd3889c9d7f230b5c1349039341d256781"


def manifest(inputs=None):
    raw = (HERE / "inputs.json").read_bytes()
    require(sha256(raw).hexdigest() == INPUTS, "changed reference manifest")
    if inputs is not None:
        require((inputs / "manifest.json").read_bytes() == raw, "different input manifest")
    return json.loads(raw)


def record_request(port, prompt, *args, **kwargs):
    # Hash the actual immutable string handed to the HTTP caller. Computing
    # this before request() keeps it outside the synchronized send clock.
    digest = sha256(prompt.encode()).hexdigest()
    stream = stagger.request(port, prompt, *args, **kwargs)
    stream["input_sha256"] = digest
    return stream


class RequestPool(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs):
        require(fn is stagger.request, "unexpected HTTP function")
        return super().submit(record_request, *args, **kwargs)


def schedule(order):
    for arm in order:
        yield arm, "warm", -1, "A"
    yield from policy.stage.schedule(order, 8)


def run(model, inputs, folder, bins, wave):
    require(wave in (0, 1), "unknown wave")
    order = ("DP", "PD")[wave]
    fixed = manifest(inputs)
    prompts = {}
    for letter in "ABCHJ":
        key = letter + "64"
        text = (inputs / (key + ".txt")).read_text()
        require(sha256(text.encode()).hexdigest() == fixed[key]["sha"], "input changed")
        prompts[letter] = text
    folder.mkdir(exist_ok=False)
    ports = {}
    previous = stagger.http.FLAGS
    flags = list(previous)
    flags[flags.index("-kv-mib") + 1] = "21"
    try:
        stagger.http.FLAGS = [*flags, "-coalesce-prefill"]
        with ExitStack() as stack, RequestPool(max_workers=2) as pool:
            for arm in order:
                require(sha256((bins / arm).read_bytes()).hexdigest() == policy.SERVERS[arm],
                        "unexpected binary")
                ports[arm] = stack.enter_context(stagger.serve(bins / arm, model, folder, arm, 16, False))
            for arm, *args in schedule(order):
                stagger.collect(pool, ports[arm], prompts, arm, *args, 64, 16, wave)
    finally:
        stagger.http.FLAGS = previous
    stagger.emit(complete=True, wave=wave, order=order, length=64, coalescing=["D", "P"])


def verify(rows, wave, seen, *, historical=False):
    require(wave in (0, 1), "wave")
    fixed = manifest()
    order = ("DP", "PD")[wave]
    plan = list(schedule(order))
    require(len(rows) == len(plan) + 5, "incomplete wave")
    require(rows[-1] == dict(complete=True, wave=wave, order=order, length=64, coalescing=["D", "P"]),
            "unexpected server configuration")
    for arm, start, end in zip(order, rows[:2], reversed(rows[-3:-1]), strict=True):
        require(start["arm"] == arm == end["arm"] and start["binary"] == policy.SERVERS[arm]
                and start["prefix"] is False and start["chunk"] == 16 and start["load_ns"] > 0
                and end["code"] == 0 and end["peak_rss_bytes"] > 0, "server startup or exit")
    high = defaultdict(lambda: (0, 0, 0))
    pairs, issues = defaultdict(dict), []
    for expected, row in zip(plan, rows[2:-3], strict=True):
        arm, group, i, cohort = expected
        require(expected == (row["arm"], row["group"], row["pair"], row["cohort"])
                and row["wave"] == wave, "changed order")
        for letter, stream in zip(cohort, row["streams"], strict=True):
            if historical:
                require("input_sha256" not in stream, "unexpected historical input hash")
            else:
                require(stream.get("input_sha256") == fixed[letter + "64"]["sha"],
                        "wrong or missing per-send input hash")
        values, on_time = clients.observe(row, 64, seen)
        if not on_time:
            issues.append(f"{wave}/{arm}/{cohort}/{i}/issue-lag")
        steps, shared, pages, peak, scratch, _ = policy.expected(arm, cohort)
        c, count = row["delta"], len(cohort)
        require(c["ticks"] == len(steps) and c["coalesced"] == shared and c["gc_cycles"] >= 0
                and c["input_tokens"] == count * 64 - shared and c["prefix_tokens_reused"] ==
                c["prefix_hits"] == 0 and c["generated_tokens"] == 8 * count and
                c["released"] == c["completed"] == c["submitted"] == count, "accounting")
        high[arm] = tuple(map(max, high[arm], (pages * PAGE, peak, scratch)))
        require((row["kv"], row["peak"], row["workspace"]) == high[arm], "storage")
        if group != "warm":
            pairs[wave, group, i, cohort][arm] = values
    return pairs, issues


def verify_fresh(rows, wave):
    import admission
    data, _ = admission.load()
    inputs = manifest()
    seen, hashes = policy.reference(inputs)
    policy.check(data["bits"]["D"], "D", inputs, seen, hashes)
    pairs, issues = verify(rows, wave, seen)
    require(not issues, "issue window " + ", ".join(issues))
    return policy.summarize(pairs)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--verify-wave":
        rows = [json.loads(line) for line in Path(sys.argv[2]).read_text().splitlines()]
        print(json.dumps(verify_fresh(rows, int(sys.argv[3])), sort_keys=True))
        sys.exit(0)
    model, inputs, folder, bins, wave = sys.argv[1:]
    run(Path(model), Path(inputs), Path(folder), Path(bins), int(wave))
