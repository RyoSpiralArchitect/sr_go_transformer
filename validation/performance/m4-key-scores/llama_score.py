# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check the Llama diagnostic and its four within-process pairs per prefix."""
import json
from pathlib import Path
from statistics import median
from llama import BASE, summarize_stages, validate_completed

HERE = Path(__file__).resolve().parent


def replay():
    folder = HERE / "llama"
    record = json.loads((folder / "result.json").read_bytes())
    if record["revision"] != BASE:
        raise ValueError("wrong baseline")
    summary = {}
    for count in (1, 2):
        events = [json.loads(line) for line in (folder / f"s{count}.jsonl").read_bytes().splitlines()]
        validate_completed([e for e in events if e["event"] != "gate_trial"], "f16", count, [128, 1024], True)
        baselines = {e["prefix"]: e["decode"] for e in events if e["event"] == "measurement"}
        for event in (e for e in events if e["event"] == "stages"):
            expected = record["cases"][str(count)][str(event["prefix"])]
            if summarize_stages(event["replays"]) != expected:
                raise ValueError("stage score differs")
        trials = [e for e in events if e["event"] == "gate_trial"]
        if [e["prefix"] for e in trials] != ([128, 1024] if count == 1 else []):
            raise ValueError("unexpected Gate/Up panel")
        for event in trials:
            rows = event["replays"]
            prefix = event["prefix"]
            schedule = [False, True, True, False, True, False, False, True]
            if [r["candidate"] for r in rows] != schedule:
                raise ValueError("wrong replay order")
            elapsed = []
            for row in rows:
                dec = row["decode"]
                if row["calls"] != (196 if row["candidate"] else 0) or any(
                    dec[k] != baselines[prefix][k] for k in ("logits_sha256","kv_sha256","token_ids","kv_payload_bytes")
                ):
                    raise ValueError("dispatch or output differs")
                times = dec["decode_step_seconds"]
                if len(times) != 7 or not all(t > 0 for t in times):
                    raise ValueError("invalid decode timings")
                elapsed.append(sum(times))
            ratios = [elapsed[1]/elapsed[0], elapsed[2]/elapsed[3], elapsed[4]/elapsed[5], elapsed[7]/elapsed[6]]
            ab, ba = median([ratios[0],ratios[3]]), median(ratios[1:3])
            wins = sum(r < 1 for r in ratios)
            summary[str(prefix)] = dict(paired_median=median(ratios), wins=wins, ab=ab, ba=ba,
                                        passed=median(ratios)<=0.98 and wins>=3 and max(ab,ba)<1)
    return summary


if __name__ == "__main__":
    print(json.dumps(replay(),indent=2))
