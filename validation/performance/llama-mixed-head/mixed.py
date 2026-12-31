# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check M4 mixed output selection against the prior held prompt candidate."""

from copy import deepcopy
import gzip
from hashlib import sha256
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "llama-inflight-prefill"))
import audit as prefill
from stagger import require, schedule
import verify_actor
from verify_http import samples, screen, summarize, verify_http

PRODUCTION = "af7ff0a7a9927a1c43442941482bd725e3872c36"
SERVER = "aa3a28e50b3946825741ea7cfe9c8a7dad697f929e5ca4361b0a60a1f8452c0b"
PROBES = {
    "mixed": "9223536883596d4c06c1f40aad27c5c0d27e3af18046f507fd8abe28aa9468ce",
    "bits": "c4af2aa0d4dde78fe087a8e34b4b52035294cd99841b350e327978e429032bd7",
}


def previous():
    data, record = prefill.load()
    prefill.verify(data, record)
    require(record["files"]["measurements.json.gz"] ==
            "b054afb3be865c1698183dc9bde09dfac39514b9bc2734a03b226197ebb47b23",
            "different in-flight study")
    require(record["misses"] == ["m4-64/different/gap", "m4-64/different/lead_gap"],
            "the earlier result must remain visible")
    return data


def refingerprints(base, run, inputs):
    seen = prefill.previous(base)
    hashes = {}
    for k in ("D", "P"):
        verify_actor.check_run(base["actor"][k], k, inputs, seen, hashes)
    # PM is the separately compiled mixed build running the same paired cases.
    normalized = deepcopy(run)
    for row in normalized["rows"][1:]:
        require(row["Case"]["Arm"] == "PM", "unexpected parity arm")
        row["Case"]["Arm"] = "P"
    verify_actor.check_run(normalized, "P", inputs, seen, hashes)
    require(len(hashes) == 5, "incomplete parity")
    return seen


def scores(pairs):
    p, m = ([r[arm]/1e6 for r in pairs] for arm in "PM")
    ratios = [v/u for u, v in zip(p, m)]
    med = statistics.median
    return dict(before_ms=med(p), after_ms=med(m), ratio=med(ratios),
                wins=sum(r < 1 for r in ratios), total=len(ratios),
                by_order=[med(r for i, r in enumerate(ratios) if (i % 4 in (1, 2)) == rev)
                          for rev in (False, True)])


def isolated(run, seen, inputs):
    header, start, *events, end = run["rows"]
    require(len(events) == 34 and end == {"witness": 2} and header["version"] == "go1.27.1"
            and header["prompt"] == inputs["A1024"]["ids"] and
            start["prompts"] == [inputs[k + "64"]["ids"] for k in "AC"],
            "wrong prompts, count or route")
    total, peak = ([{} for _ in range(16)] for _ in range(2))
    # The first conditioning call crosses position 64. Each of four attention
    # lanes grows by 32 float32 values before the candidate's first call.
    require(start["workspace"] == 14543872, "unexpected preparation workspace")
    for j, r in enumerate(events):
        i = j//2 - 1
        arm = ("MP" if i % 4 in (1, 2) else "PM")[j % 2]
        require(r["round"] == i and r["arm"] == arm and len(r["ns"]) == 7 and
                all(type(t) is int and t > 0 for t in r["ns"]), "mixed timing order")
        require(r["workspace"] == start["workspace"] + 4*32*4, "workspace drift")
        require(len(r["logits"]) == 7 and r["ids"] == seen["A", 64, 8][0] and
                r["logits"] == events[0]["logits"] and r["kv"] == events[0]["kv"],
                "different output or KV")
        require(all(len(h) == 64 and all(t in "0123456789abcdef" for t in h)
                    for h in r["logits"] + [r["kv"], start["first"]]), "malformed digest")
        if i >= 0:
            total[i][arm] = sum(r["ns"])
            peak[i][arm] = max(r["ns"])
    return {"seven": scores(total), "slowest": scores(peak)}


def check_interruption(stopped):
    # The first reverse launch stopped inside the second model load.
    # Nothing from that run can be scored as an HTTP observation.
    require(len(stopped) == 2, "missing interrupted launch")
    for run, elapsed in zip(stopped, (39.28, 47.84)):
        check_stopped_load(run, elapsed)


def check_stopped_load(run, elapsed):
    samples = run["host"]
    require((run["wave"], run["length"]) == (1, 64) and
            len(samples) >= 5 and samples[-2]["elapsed"] == elapsed and
            samples[-2]["available"] == 41 and
            all(s["ac"] and s["free_mib"] >= 4096 and
                s["swapouts"] == samples[0]["swapouts"] for s in samples),
            "wrong host interruption")
    prefill.guard(dict(pre=run["pre"], host=samples[:-2] + samples[-1:]), "m4",
                  interrupted=True)
    events = run["rows"]
    require(len(events) == 3 and not any("streams" in r for r in events) and
            [r["arm"] for r in events] == ["P", "D", "P"] and
            events[0]["binary"] == SERVER and events[0]["load_ns"] > 0 and
            events[0]["chunk"] == 16 and events[0]["prefix"] is False and
            events[1]["code"] != 0 and events[2]["code"] == 0,
            "unexpected requests in interrupted launch")


LATE = "64/reverse/D/BA/5/issue-lag"


def rejected_wave(rows, binaries, seen):
    """Keep the original rejection and describe every pair, including the late one."""
    try:
        verify_http(rows, 64, 1, True, binaries, seen)
    except ValueError as exc:
        require(str(exc) == "issue lag", "different reason for rejecting reverse wave")
    else:
        raise ValueError("the reverse wave must fail its issue window")
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    require(sha256(raw).hexdigest() ==
            "b10e64b38ba8438171c0f60e0b65042f7b45bd1a5b435f5a9afe6c0eebfcc54a",
            "changed rejected wave")

    # The strict check stops at the late send. Audit the rest of the
    # records too. Nothing from this wave can qualify a release.
    pairs = {}
    for row, key in zip(rows[2:-3], schedule("PD", 1, 64), strict=True):
        arm, group, i, cohort = key
        require((row["arm"], row["group"], row["pair"], row["cohort"], row["wave"]) ==
                (*key, 1), "changed reverse order")
        if key != ("D", "matching", 5, "BA"):
            obs = samples(row, 64, True, seen)
        else:
            lead, follow = row["streams"]
            require(follow["start"] == 86_507_417 and row["delta"]["ticks"] == 19 and
                    row["delta"]["input_tokens"] == 128 and row["delta"]["coalesced"] == 0,
                    "wrong late observation")
            for letter, stream in zip(cohort, (lead, follow)):
                require((stream["ids"], stream["text"], stream["finish"], len(stream["times"]))
                        == seen[letter, 64, 8] and stream["first"] == stream["ids"],
                        "wrong output in late observation")
            obs = verify_actor.timing([lead["times"], follow["times"]])
            obs["follow"] = (follow["times"][0] - follow["start"]) / 1e6
        if group != "warm":
            pairs.setdefault((1, group, i, cohort), {})[arm] = obs
    return pairs


def compute(data):
    base = previous()
    inputs = prefill.read(prefill.HERE / "inputs.json")
    require(data["binary"] == {"D": base["binary"]["m4"]["D"], "P": SERVER}
            and data["probes"] == PROBES and data["revision"] == PRODUCTION
            and data["model"] == base["models"]["m4"], "build identity")
    expected = dict(base["source"])
    expected["cmd/monolith/monolith.go"] = "269fb85469d261369d4f6b8bf3cbf0f61479dcd1657771b067f590a3f6fff23e"
    expected["cmd/monolith/q8_head_darwin_arm64.go"] = "049a3ba26373b34443d4fde14697f10e41d1943e8bca00728782b461da37be32"
    require(data["source"] == expected, "runtime delta")
    for probe in ("bits", "mixed"):
        prefill.guard(data[probe], "m4")
    check_interruption(data["stopped"])
    seen = refingerprints(base, data["bits"], inputs)
    result = {"mixed": isolated(data["mixed"], seen, inputs)}
    seven = result["mixed"]["seven"]
    misses = []
    if seven["ratio"] > .98 or seven["wins"] < 11:
        misses.append("mixed/seven")
    if result["mixed"]["slowest"]["ratio"] > 1.05:
        misses.append("mixed/slowest")
    require(set(data["http"]) == {"64"}, "no long timing after failed send window")
    waves = data["http"]["64"]
    require(len(waves) == 2, "both HTTP waves required")
    for run in waves:
        prefill.guard(run, "m4")
    pairs = verify_http(waves[0]["rows"], 64, 0, True, data["binary"], seen)
    pairs.update(rejected_wave(waves[1]["rows"], data["binary"], seen))
    result["64"] = summarize(pairs)
    misses.append(LATE)
    misses.extend("64/" + key for key in screen(result["64"]))
    return result, sorted(misses)


COVERAGE = "1cfc05a752d397e0cb10983d1c4082e4210708c634c00dcb6ca3646598cf9c5d"


def verify(data, decision, release=False):
    results, misses = compute(data)
    require(results == decision["results"] and misses == decision["misses"] and
            decision["status"] == ("candidate" if misses else "passed"), "decision drift")
    prefill.host_samples.verify(data, HERE, COVERAGE)
    if release:
        require(not misses, "unmet performance criteria " + ", ".join(misses))
    return results


def load():
    record = prefill.read(HERE / "candidate.json")
    for name in ("measurements.json.gz", "protocol.txt", "mixed_test.go.txt",
                 "screen.patch.gz", "candidate.patch.gz", "prepare_test.py"):
        require(prefill.digest(HERE / name) == record["files"][name], "changed file " + name)
    data = json.loads(gzip.decompress((HERE / "measurements.json.gz").read_bytes()))
    return data, record


def check_source(data):
    root = HERE.parents[2]
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder)
        # Replay against the measured parent, including after the cancellation
        # accounting fix. Never apply the historical patch to the live checkout.
        original = subprocess.check_output(
            ["git", "archive", prefill.PAIR, "go.mod", "go.sum", "cmd/monolith"], cwd=root)
        subprocess.run(["tar", "-xf", "-"], cwd=target, input=original, check=True)
        require(prefill.current_sources(target) == previous()["source"], "different pre-study production sources")
        patch = gzip.decompress((HERE / "candidate.patch.gz").read_bytes())
        subprocess.run(["git", "apply", "--no-index", "-"], cwd=target, input=patch, check=True)
        require(prefill.current_sources(target) == data["source"], "different candidate sources")


if __name__ == "__main__":
    args = sys.argv[1:]
    require(args in ([], ["--check-source"], ["HEAD"]),
            "usage: mixed.py [--check-source | HEAD]")
    data, record = load()
    result = verify(data, record, release=args == ["HEAD"])
    if args == ["--check-source"]:
        check_source(data)
    if args == ["HEAD"]:
        require(prefill.committed_sources(HERE.parents[2]) == data["source"],
                "different production sources")
    print("Fixed-KV mixed calls", result.pop("mixed"))
    for length, groups in result.items():
        for group, metrics in groups.items():
            print("Descriptive only", length, group, *(f"{k}={metrics[k]['ratio']:.4f}"
                                  for k in ("lead", "follow", "last", "lead_gap", "gap")))
    print("Status", record["status"], record["misses"])
