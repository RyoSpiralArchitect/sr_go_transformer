# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the opt-in paired Q8 head, separately from prompt reuse."""

import gzip
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "llama-inflight-prefill"))
import audit as prefill
import integration
from intel import intel_order, prepare
from stagger import require
from verify_http import screen, summarize, verify_http

PREVIOUS = "b054afb3be865c1698183dc9bde09dfac39514b9bc2734a03b226197ebb47b23"
MEASURED = "611e313a16a1eb741b96381477a62b7ba7508fbd36560911822a0522964ee06a"
REVIEWED = "824ac7b787ec1a7351cd16b05a9feb09a456219ada70a1947cdf9b1d0ea2645b"
PROBE = "0c563e8f5ff3fb10e9f9544bd8efc621b51731329e496d0a680ef4ccc421de62"
SERVER = "1a69d61078160b0812edc84de95ea424aa702e49d5f9527372b7a1067396d67b"
DECODE = "913497582d9dfe2b45fdbd54637197da878d8860f541132ffa48205334578a0c"


def stage(folder):
    prepare(folder)
    path = folder / "http_probe.py"
    text = path.read_text()
    old = '    path = folder / (arm + ".server")'
    require(text.count(old) == 1, "unexpected server launcher")
    extra = '    if arm == "P":\n        env.update(MONOLITH_Q8_HEAD_AVX2="pair")\n'
    path.write_text(text.replace(old, extra + old))


def cost(run):
    prefill.guard(run, "intel")
    rows = run["rows"]
    require(len(rows) == 26 and run["passed"] is True, "incomplete Q8 probe")
    times = {"P": [], "V": []}
    for j, r in enumerate(rows):
        i = j//2 - 1
        arm = ("VP" if i % 4 in (1, 2) else "PV")[j % 2]
        require(r["round"] == i and r["arm"] == arm and r["ns"] > 0 and
                r["values"] == 256512 and r["rows"] == 128256 and
                (r["first"], r["last"]) == (3281432901, 3285464374), "Q8 probe sample")
        if i >= 0:
            times[arm].append(r["ns"]/1e6)
    ratios = [v/p for p, v in zip(times["P"], times["V"])]
    med = statistics.median
    return dict(before_ms=med(times["P"]), after_ms=med(times["V"]),
                ratio=med(ratios), wins=sum(v < 1 for v in ratios), total=len(ratios))


def previous():
    data, record = prefill.load()
    require(record["files"]["measurements.json.gz"] == PREVIOUS, "unexpected prompt evidence")
    prefill.verify(data, record)
    return data


def decode(run, expected, tokens):
    prefill.guard(run, "intel")
    start, *rows = run["rows"]
    require(len(rows) == 26 and run["passed"] is True and start["version"] == "go1.27.1"
            and start["prompts"] == [tokens[k + "64"] for k in "AB"], "decode setup")
    totals, peaks = ({"P": [], "V": []} for _ in range(2))
    for j, r in enumerate(rows):
        i = j//2 - 1
        arm = ("VP" if i % 4 in (1, 2) else "PV")[j % 2]
        require(r["round"] == i and r["arm"] == arm and len(r["ns"]) == 8 and
                all(type(t) is int and t > 0 for t in r["ns"]), "decode schedule")
        require(r["ids"] == [expected[k, 64, 8][0] for k in "AB"] and
                len(r["logits"]) == 8 and all(len(pair) == 2 for pair in r["logits"]) and
                len(r["kv"]) == 2 and r["workspace"] > 0 and
                all(r[key] == rows[0][key] for key in ("logits", "kv", "workspace")),
                "decode mismatch")
        hashes = r["kv"] + [h for pair in r["logits"] for h in pair]
        require(all(len(h) == 64 and all(c in "0123456789abcdef" for c in h) for h in hashes),
                "malformed digest")
        if i >= 0:
            totals[arm].append(sum(r["ns"][1:])/1e6)
            peaks[arm].append(max(r["ns"][1:])/1e6)

    def paired(times):
        med = statistics.median
        ratios = [v/p for p, v in zip(times["P"], times["V"])]
        return dict(before_ms=med(times["P"]), after_ms=med(times["V"]),
                    ratio=med(ratios), wins=sum(v < 1 for v in ratios), total=len(ratios))

    return {"seven": paired(totals), "slowest": paired(peaks)}


def compute(data):
    base = previous()
    stop = data["preflight_stop"]
    require(0 < len(stop) <= 6 and all(v["stage"] == "ready" for v in stop)
            and sum(stop[-1]["pool"]) > .25, "missing preflight stop")
    additions = {"cmd/monolith/q8_head_linux_amd64." + ext for ext in ("go", "s")}
    require(set(data["source"]) == set(base["source"]) | additions and
            all(data["source"][k] == h for k, h in base["source"].items()), "production delta")
    require(data["probe"] == PROBE and data["decode_probe"] == DECODE and
            data["model"] == base["models"]["intel"]
            and data["tokens"] == base["intel_tokens"] and data["binary"] ==
            {"D": base["binary"]["intel"]["D"], "P": SERVER}, "different binary or checkpoint")
    measured = cost(data["head"])
    misses = []
    if measured["ratio"] > .90 or measured["wins"] < 9:
        misses.append("head")
    # Keep only expected token signatures across studies. Never pool their timings.
    seen = {}
    for i, run in enumerate(base["http"]["intel-64"]):
        verify_http(run["rows"], 64, i, True, base["binary"]["intel"], seen, intel_order)
    pairs = {}
    require(len(data["waves"]) == 2, "both HTTP waves required")
    for i, run in enumerate(data["waves"]):
        prefill.guard(run, "intel")
        pairs.update(verify_http(run["rows"], 64, i, True, data["binary"], seen, intel_order))
    http = summarize(pairs)
    misses.extend(screen(http))
    repeat = decode(data["decode"], seen, data["tokens"]["P"])
    if repeat["seven"]["ratio"] > .95 or repeat["seven"]["wins"] < 9:
        misses.append("decode/seven")
    if repeat["slowest"]["ratio"] > 1.05:
        misses.append("decode/slowest")
    return dict(head=measured, http=http, decode=repeat), sorted(misses)


COVERAGE = "ebdb410590e90fcd7867a16c5d2ac601f285ac979d644bf51c4a45ef0788917a"


def verify(data, decision, release=False):
    results, misses = compute(data)
    require(results == decision["results"] and misses == decision["misses"] and
            decision["status"] == ("candidate" if misses else "passed"), "decision drift")
    prefill.host_samples.verify(data, HERE, COVERAGE)
    if release:
        require(not misses, "unmet performance criteria " + ", ".join(misses))
    return results


def load():
    record = prefill.read(HERE / "decision.json")
    for name in ("measurements.json.gz", "protocol.txt", "cost_test.go.txt",
                 "protocol-decode.txt", "decode_test.go.txt"):
        folder = HERE / "measured" if name == "cost_test.go.txt" else HERE
        require(sha256((folder / name).read_bytes()).hexdigest() == record["files"][name],
                "changed file " + name)
    require(prefill.digest(HERE / "cost_test.go.txt") ==
            "1560f439f711ee3299666056adbe62b939cd3403166936faafcdcd22727b058f",
            "changed guarded probe")
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, record


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--stage":
        stage(Path(args[1]))
        sys.exit(0)
    require(args in ([], ["--check-source"], ["HEAD"]),
            "usage: study.py [--stage PATH | --check-source | HEAD]")
    data, record = load()
    results = verify(data, record, release=args == ["HEAD"])
    if args:
        integration.verify(HERE.parents[2], data["source"], MEASURED, REVIEWED, args == ["HEAD"])
    print("Q8 probe", results["head"])
    print("Fixed-KV decode", results["decode"])
    for group, metrics in results["http"].items():
        print(group, *(f"{k}={metrics[k]['ratio']:.4f}"
                       for k in ("lead", "follow", "last", "lead_gap", "gap")))
    print("Status", record["status"], record["misses"])
