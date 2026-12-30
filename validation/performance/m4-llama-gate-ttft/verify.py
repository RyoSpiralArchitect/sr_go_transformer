# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the offline M4 measurements and summarize paired client-side latency."""

from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import median
import gzip
import json
import subprocess
import sys

from http_probe import OLD, require, schedules

HERE = Path(__file__).resolve().parent
PROMPT = "d8edee0b0aa8b0ee18e20734ca5c90a236b2adfc7512b04ceabc8eabbb721c83"
REPLAY = "f169fb7479dcb1946bd9c2a65811a4b1d32854a2eff823f5ee875d5ad8094b6a"
CAPTURE = "993239081015a8eb9db050c00d4caef60d569b7a156cc18d1ab3a99dc7377d2d"
SERIES = {"http": ("cache", 1024, 64), "short": ("cold", 64, 16), "long": ("long", 1024, 64)}
STAGES = ("BP", "PK", "BK")


def check_setup(load):
    require(load["version"] == "go1.27.1" and load["prompt"] == PROMPT and load["load"] > 0,
            "wrong replay setup")


def verify_replay(data):
    for arm in "BPK":
        load, *events = data["replay"][arm]
        check_setup(load)
        require(sha256(json.dumps(events, sort_keys=True).encode()).hexdigest() == REPLAY,
                "logit, live KV, token, position or workspace mismatch in " + arm)


def check_host(samples):
    require(len(samples) >= 3 and samples[0]["available"] >= 56 and
            all(r["ac"] and r["free_mib"] >= 4096 and r["available"] >= 42 and
                r["swapouts"] == samples[0]["swapouts"] for r in samples), "host guard")


def trace(steps):
    return [{k: v for k, v in x.items() if k != "forward_ns"} for x in steps]


def verify_admission(data):
    expected_ids = [OLD["A"], OLD["B"]]
    live = None
    for delay in (0, 1):
        reference = None
        for arm in "BPK":
            archive = data["admission"][arm + str(delay)]
            check_host(archive["host"])
            load, *steps, stats = archive["obs"]
            check_setup(load)
            require(len(steps) == stats["ticks"] == 39+7*delay and stats["delay"] == delay
                    and stats["pages"] == stats["free"] == 66-2*delay and stats["peak"] == 66
                    and stats["page_bytes"] == 3670016 and stats["reserved"] == 0
                    and stats["ids"] == expected_ids, "admission replay mismatch")
            if live is None:
                live = stats["live"]
            require(live == stats["live"], "live KV changed with admission order")
            tick_rows = ([[64]] + [[32, 32]]*30 + [[1, 1]]*7 + [[57]] + [[1]]*7
                         if delay else [[32, 32]]*32 + [[1, 1]]*7)
            require([s["chunks"] for s in steps] == tick_rows and
                    max(s["workspace"] for s in steps) == 8907264, "unexpected forward plan")
            cursors = [0] if delay else [0, 0]
            allocated = 0
            for i, x in enumerate(steps):
                if delay and i == 1:
                    cursors.append(0)
                require(x["tick"] == i and x["forward_ns"] > 0 and x["before"] == cursors
                        and len(x["chunks"]) == len(cursors), "incomplete admission replay")
                cursors = [pos+n for pos, n in zip(cursors, x["chunks"])]
                allocated = max(allocated, sum((pos+31)//32 for pos in cursors))
                require(x["reserved"] == 33*len(cursors) and x["pages"] == allocated,
                        "reservation or page count differs")
                # The last generated token is never forwarded.
                cursors = [pos for pos in cursors if pos < 1024+7]
            require(not cursors, "unfinished session")
            if reference is None:
                reference = trace(steps)
            require(reference == trace(steps), "schedule, logits, KV or storage changed")
    for name, run in data.get("interruptions", {}).items():
        if name.startswith("interrupted-admission"):
            key = name.removeprefix("interrupted-admission").split("-")[0]
            complete = data["admission"][key]["obs"][1:-1]
            partial = [x for x in run["obs"] if "tick" in x]
            require(trace(partial) == trace(complete[:len(partial)]),
                    "interrupted replay differs from the completed run")


def cohort_times(data, seen):
    """Client-free secondary timing with both streams queued before the actor starts."""
    stats = dict(submitted=2, completed=2, canceled=0, failed=0, rejected=0, active=0, queue=0,
                 kv_reserved_bytes=0, kv_allocated_bytes=231 << 20, input_tokens=2048,
                 generated_tokens=16, ticks=39, slow_consumers=0, peak_tick_tokens=64, released=2,
                 computing=0, admission_used=0, kernel_workers=4, workspace_float_bytes=8907264,
                 prefix_hits=0, prefix_tokens_reused=0, prefix_bytes=0)
    require(set(data["cohort"]) == {a + w for a in "BPK" for w in "01"}, "cohort runs")
    result = {}
    for wave, order in enumerate(("BPK", "KPB")):
        for arm in order:
            key = arm + str(wave)
            run = data["cohort"][key]
            check_host(run["host"])
            load, row = run["obs"]
            check_setup(load)
            require(row["order"] == ("AB", "BA")[wave] and row["stats"] == stats,
                    "cohort order, schedule or release")
            require(row["ids"] == [OLD[c] for c in "AB"] and
                    row["text"] == [seen[(1024, c, 8)][2] for c in "AB"], "cohort output")
            require(len(row["times"]) == 2 and
                    all(len(t) == 8 and 0 < t[0] and sorted(t) == t for t in row["times"]),
                    "cohort token times")
            result[key] = max(t[0] for t in row["times"]) / 1e6
    return result


def verify_capture(rows):
    load, inputs, result, *samples = rows
    check_setup(load)
    require(inputs["prefix"] == 1023 and result["sha"] == CAPTURE, "changed captured batch")
    it = iter(samples)
    for workers in (4, 1):
        for kind, count in (("gate_up", 56), ("down", 28), ("projections", 112)):
            pairs = []
            for r in range(-1, 10):
                elapsed = defaultdict(list)
                for pos, arm in enumerate("TBBT" if r % 2 else "BTTB"):
                    x = next(it)
                    require((x["workers"], x["kind"], x["round"], x["pos"], x["arm"], x["count"])
                            == (workers, kind, r, pos, arm, count) and x["ns"] > 0, "capture schedule")
                    elapsed[arm].append(x["ns"] / 1e6)
                if r >= 0:
                    pairs.append(tuple(median(elapsed[a]) for a in "BT"))
            yield workers, kind, summary(pairs)
    require(next(it, None) is None, "additional capture rows")


def check_request(x, n, chunk, wave, expected, seen):
    arm, kind, pair, cohort, limit = expected
    clients = len(cohort)
    require((x["arm"], x["kind"], x["pair"], x["cohort"], x["limit"]) == expected
            and (x["n"], x["chunk"], x["wave"]) == (n, chunk, wave)
            and len(x["streams"]) == clients, "unexpected request")
    delta = x["delta"]
    reused = clients if kind != "cold" else 0
    require(delta["submitted"] == delta["completed"] == delta["released"] == clients
            and delta["generated_tokens"] == sum(len(s["times"]) for s in x["streams"])
            and delta["prefix_hits"] == reused and delta["prefix_tokens_reused"] == reused*(n-1)
            and delta["input_tokens"] == clients*n - reused*(n-1) and delta["ticks"] > 0,
            "server accounting")
    for label, s in zip(cohort, x["streams"]):
        times = s["times"]
        require(0 < len(times) <= limit and s["finish"] in ("eos", "length")
                and (len(times) == limit or s["finish"] == "eos")
                and 0 < times[0] <= times[-1] <= s["end"] and sorted(times) == times,
                "incomplete stream")
        if len(times) <= 8:
            require(s["first"] == s["ids"], "token digest differs")
        if n == 1024:
            require(s["first"] == OLD[label] and len(times) >= 8, "eight-token digest")
        key = (n, label, limit)
        digest = (s["first"], s["ids"], s["text"], s["finish"], len(times))
        require(seen.setdefault(key, digest) == digest, "changed output across builds or runs")


def check_run(data, name, order, wave, seen):
    run = data["waves"][name + order + str(wave)]
    check_host(run["host"])
    yield from request_rows(data, name, order, wave, seen, run["obs"])


def request_rows(data, name, order, wave, seen, rows):
    suite, n, chunk = SERIES[name]
    obs = iter(rows)
    prefix = suite == "cache"
    # Check all requests, including startup and conditioning. Only the
    # empty-prefix single in the cache study is a timed startup request.
    def take(expected):
        x = next(obs)
        check_request(x, n, chunk, wave, expected, seen)
        require(x["prefix"] == (112 << 20 if prefix else 0) and
                x["prefix"] <= x["kv"] <= 1024 << 20 and x["workspace"] > 0, "storage")
        # At most two live requests. Short prompts can finish on separate
        # ticks and reuse a freed page. Compare to the same admission bound.
        pages = 65 if prefix else 2 * ((n + x["limit"] + 31) // 32)
        stride = ((n + x["limit"] - 1 + 31) // 32) * 32
        elements = min(64, 2 * chunk)*30720 + 2*128256 + 4*stride
        require(x["kv"] <= pages*3670016 and x["workspace"] <= 4*elements,
                "unexpected page or workspace growth")
        return x

    for arm in order:
        start = next(obs)
        require((start["arm"], start["binary"], start["chunk"], start["prefix"]) ==
                (arm, data["builds"][arm]["binary"], chunk, prefix) and start["load_ns"] > 0,
                "wrong binary or startup")
        if suite != "long":
            x = take((arm, "cold", -1, "A", 8))
            if prefix:
                yield x
    for expected in schedules(order, n, wave, suite):
        x = take(expected)
        if x["kind"] != "prepare":
            yield x
    for arm in reversed(order):
        stop = next(obs)
        require(stop["arm"] == arm and stop["code"] == 0 and stop["peak_rss_bytes"] > 0,
                "server shutdown")
    require(next(obs) == dict(chunk=chunk, complete=True, n=n, order=order, suite=suite, wave=wave)
            and next(obs, None) is None, "incomplete run")


def latency(x):
    streams = [s["times"] for s in x["streams"]]
    first = [s[0] for s in streams]
    last = max(s[-1] for s in streams)
    gaps = [b-a for s in streams for a, b in zip(s, s[1:])]
    return {"ttft": max(first) / 1e6, "span": (last-min(first)) / 1e6,
            "gap": max(gaps, default=0) / 1e6, "last": last / 1e6}


def stream_timing(x):
    """Descriptive follow-up. Distinguish admission skew from time within each response."""
    t = [s["times"] for s in x["streams"]]
    latest = max(a[0] for a in t)
    return dict(skew=(latest - min(a[0] for a in t)) / 1e6,
                longest=max(a[-1] - a[0] for a in t) / 1e6,
                separate=latest > min(a[-1] for a in t))


def summary(pairs):
    a, b = zip(*pairs)
    ratios = [y/x for x, y in pairs]
    return median(a), median(b), median(ratios), sum(v < 1 for v in ratios), len(pairs)


def compare(data, stage, seen, series=SERIES):
    cells = defaultdict(dict)
    for name in series:
        for wave, order in enumerate((stage, stage[::-1])):
            for x in check_run(data, name, order, wave, seen):
                cell = (x["kind"], x["n"], len(x["cohort"]))
                pair = cells[cell].setdefault((wave, x["pair"]), {})
                require(x["arm"] not in pair, "duplicate request")
                pair[x["arm"]] = x
    for cell, observations in cells.items():
        pairs = [(r[stage[0]], r[stage[1]]) for r in observations.values()]
        yield cell, pairs


def report(label, result):
    a, b, ratio, wins, size = result
    print(f"{label:<33} {a:10.3f} {b:10.3f} {ratio:7.4f} {wins:2d}/{size}")


def assess(stage, rows):
    """Apply the predeclared limits to medians of within-pair ratios."""
    result = {}
    for (kind, n, clients), pairs in rows:
        metric = "ttft" if kind == "cold" else "span"
        values = [(latency(a)[metric], latency(b)[metric]) for a, b in pairs]
        a, b, ratio, wins, size = summary(values)
        if kind == "cold":
            if stage == "PK":
                passed = ratio < 0.90 and wins == size if n == 1024 else ratio <= 1.03
            else:
                passed = ratio < 0.70
                if n == 1024 and (stage == "BK" or clients == 1):
                    passed = passed and wins == size
        elif stage == "PK":
            passed = ratio <= 0.97 and wins*2 > size if kind == "warm" else ratio <= 1.03
        elif clients == 1:
            passed = ratio <= 1.03
        else:
            passed = ratio <= 0.97 and (kind != "warm" or wins*2 > size)
        result[f"{kind}-{n}-x{clients}"] = dict(
            before_ms=round(a, 3), after_ms=round(b, 3), paired_ratio=round(ratio, 5),
            wins=wins, pairs=size, passed=passed)
    require(len(result) == 8, "missing cell")
    return result


def current_sources(root):
    paths = [root / "go.mod", root / "go.sum"]
    paths.extend(p for p in (root / "cmd/monolith").iterdir()
                 if p.suffix in (".go", ".s") and not p.name.endswith("_test.go"))
    return {str(p.relative_to(root)): sha256(p.read_bytes()).hexdigest() for p in paths}


def committed_sources(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    files = git("ls-tree", "-r", "--name-only", "-z", "HEAD", "--", "cmd/monolith").decode()
    names = [name for name in files.split("\0") if str(Path(name).parent) == "cmd/monolith"
             and name.endswith((".go", ".s")) and not name.endswith("_test.go")]
    return {name: sha256(git("show", "HEAD:" + name)).hexdigest()
            for name in names + ["go.mod", "go.sum"]}


def verify_files(root, decision):
    for name in ("measurements.json.gz", "screens.json.gz", "capture.patch.gz",
                 "capture_test.go.txt", "replay_test.go.txt", "admission_test.go.txt",
                 "cohort_test.go.txt", "http_probe.py"):
        require(sha256((root / name).read_bytes()).hexdigest() == decision["sha256"][name],
                "archive digest differs for " + name)
    data = json.loads(gzip.decompress((root / "measurements.json.gz").read_bytes()))
    require(data["revisions"] == decision["revisions"] and set(data["revisions"]) == set("BPK"),
            "source revision changed")
    return data


def check_model(folder, expected):
    for name, digest in expected.items():
        require(Path(name).name == name and name not in ("", ".", ".."), "invalid input name")
        h = sha256()
        with (folder / name).open("rb") as f:
            while block := f.read(1024 * 1024):
                h.update(block)
        require(h.hexdigest() == digest, "model file differs for " + name)


def verify_exclusions(data, seen):
    """Keep host eligibility separate from whether every response arrived."""
    for name, run in data["interruptions"].items():
        host = run["host"]
        reasons = {"power": any(not r["ac"] for r in host),
                   "memory": min(r["available"] for r in host) < 42,
                   "disk": min(r["free_mib"] for r in host) < 4096,
                   "swap": any(r["swapouts"] != host[0]["swapouts"] for r in host)}
        require(run["eligible"] is False and reasons[run["reason"]], "unexplained stop in " + name)
        key = name.removeprefix("interrupted-").rsplit("-", 1)[0]
        if key.startswith(("admission", "cohort")):
            continue
        reference = data["waves"][key]["obs"]
        obs = run["obs"]
        require(run["finished"] is bool(obs and obs[-1].get("complete")), "completion marker")
        if run["finished"]:
            list(request_rows(data, key[:-3], key[-3:-1], int(key[-1]), seen, obs))
            continue
        # A guard can stop a server before the next complete request.
        prefix = [r for r in reference if "streams" in r]
        rows = [r for r in obs if "streams" in r]
        require(len(rows) <= len(prefix), "unexpected extra request")
        for r, ref in zip(rows, prefix):
            expected = tuple(ref[k] for k in ("arm", "kind", "pair", "cohort", "limit"))
            check_request(r, ref["n"], ref["chunk"], ref["wave"], expected, seen)
    for name, host in data["deferred"].items():
        require(len(host) == 1 and host[0]["available"] < 56, "unexplained deferral in " + name)


def verify_decision(decision, *, publication=False):
    stages = decision["stages"]
    misses = [stage + ":" + key for stage in STAGES
              for key, cell in stages[stage].items() if not cell["passed"]]
    require(set(stages) == set(STAGES) and decision["selected"] == "K"
            and sorted(decision["missing_criteria"]) == sorted(misses)
            and decision["status"] == ("candidate" if misses else "passed"),
            "inconsistent decision")
    if publication:
        require(not misses, "publication requires all timing checks to pass: " + ", ".join(misses))


def main():
    model = len(sys.argv) == 3 and sys.argv[1] == "--check-model"
    require(model or sys.argv[1:] in ([], ["--check-source"], ["HEAD"]),
            "usage: verify.py [--check-model DIR | --check-source | HEAD]")
    decision = json.loads((HERE / "decision.json").read_text())
    data = verify_files(HERE, decision)
    if model:
        check_model(Path(sys.argv[2]), data["model"])
        print("Verified the local model files.")
    elif sys.argv[1:]:
        read = committed_sources if sys.argv[1] == "HEAD" else current_sources
        require(read(HERE.parents[2]) == data["builds"][decision["selected"]]["source"],
                "the current monolith sources differ from the selected build")
    expected = {name+order+str(wave) for name in SERIES for stage in STAGES
                for wave, order in enumerate((stage, stage[::-1]))}
    require(set(data["waves"]) == expected, "missing or extra run")
    for stage in (*STAGES, "admission", "cohort"):
        path = HERE / ("protocol-" + stage.lower() + ".txt")
        require(sha256(path.read_bytes()).hexdigest() == data["protocols"][path.name], "protocol")
    for name in ("capture-measured", "parityB", "parityP", "parityK", "pilot-measured"):
        check_host(data["control_host"][name])
    verify_replay(data)
    verify_admission(data)
    print("Median times in ms                  before      after   ratio   wins")
    for workers, kind, result in verify_capture(data["capture"]):
        report(f"fixed {workers}w {kind}", result)
    seen = {}
    for stage in STAGES:
        cells = list(compare(data, stage, seen))
        require(assess(stage, cells) == decision["stages"][stage], "changed result in " + stage)
        for (kind, n, clients), pairs in cells:
            for key in ("ttft", "span", "gap", "last"):
                report(f"{stage} {kind} {n} x{clients} {key}",
                       summary([(latency(a)[key], latency(b)[key]) for a, b in pairs]))
            if clients == 2:
                left, right = zip(*[(stream_timing(a), stream_timing(b)) for a, b in pairs])
                report(f"{stage} {kind} {n} x2 longest stream",
                       summary([(a["longest"], b["longest"]) for a, b in zip(left, right)]))
                for arm, rows in zip(stage, (left, right)):
                    skew = median(r["skew"] for r in rows)
                    separated = sum(r["separate"] for r in rows)
                    print(f"  {arm} median first-token skew {skew:.3f} ms, "
                          f"disjoint arrivals {separated}/{len(rows)}")
    verify_decision(decision, publication=sys.argv[1:] == ["HEAD"])
    verify_exclusions(data, seen)
    for key, ms in cohort_times(data, seen).items():
        print(f"Prequeued {key}, later first token {ms:.3f} ms")
    print("Verified three numerical replays, six admission runs, six prequeued cohorts, "
          "fixed inputs and 18 server comparisons.")


if __name__ == "__main__":
    main()
