# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Combine balanced triplets and verify the actual boundaries in each layer."""
import json
import sys
from pathlib import Path
from statistics import median

if __package__:
    from .shift import HERE, SHIFTS, paired, schedule, validate
else:
    from shift import HERE, SHIFTS, paired, schedule, validate
from order.caller import evaluate
from hybrid.replay import summarize as matched


def finish_summary(records):
    """Separate the signed group contrast from the spread inside each dispatch."""
    offsets = [[job[4] for job in layer] for s in records for step in s["Trace"] for layer in step]
    n = len(offsets)
    last = [v.index(max(v)) for v in offsets]
    gap = [(a + c - b - d) / 2 for a, b, c, d in offsets]
    spread = [max(v) - min(v) for v in offsets]
    return dict(
        calls=n,
        last_by_position=[last.count(i) for i in range(4)],
        share02=sum(p in (0, 2) for p in last) / n,
        finish_offsets_ns=[sum(col) / n for col in zip(*offsets)],
        delta02_ns=sum(gap) / n,
        median_delta02_ns=median(gap),
        median_spread_ns=median(spread),
        tied=sum(v.count(max(v)) > 1 for v in offsets),
    )


def summarize(rows, mode):
    triplets, controls = [], []
    arms = {a: [] for a in SHIFTS}
    for i, name in enumerate(("forward", "reverse"), 1):
        for pair in range(1, 16):
            samples = [r for r in rows[mode + str(i)] if r["pair"] == pair]
            order = "".join(r["arm"] for r in samples)
            if len(order) == 2:
                x, y = samples
                controls.append(
                    dict(panel=name, order=order, ratio=sum(y["sample"]["ns"]) / sum(x["sample"]["ns"]))
                )
                continue
            group = {}
            for r in samples:
                arm = r["arm"]
                s = r["sample"]
                arms[arm].append(s)
                group[arm] = s["ns"] if mode == "T" else [sum(layer) for layer in s["Joined"]]
            # B, C and H denote the two references and the candidate in the prior scorer.
            translate = str.maketrans("BRS", "BCH")
            triplets.append(
                (name, order.translate(translate), {k.translate(translate): v for k, v in group.items()})
            )
    result = matched(triplets, controls)
    back = str.maketrans("BCH", "BRS")
    for section in ("arms", "comparisons"):
        result[section] = {k.translate(back): v for k, v in result[section].items()}
    for ref in result["comparisons"].values():
        for metric in ref["metrics"].values():
            metric["strata"] = {k.replace("H_", "S_"): v for k, v in metric["strata"].items()}
    if mode == "T":
        result["criteria_met"] = result.pop("advance")
        return result
    timing = {k: v["metrics"]["total"] for k, v in result["comparisons"].items()}
    # The ordinary timing screen only applies to the full decoder.
    for metric in timing.values():
        del metric["passed"]
    details = {}
    for arm, records in arms.items():
        details[arm] = finish_summary(records)
        paired.require(details[arm]["calls"] == 4704, "diagnostic coverage")
        details[arm]["by_pass"] = {
            tag: finish_summary([r["sample"] for r in rows[tag] if r["kind"] == "mixed" and r["arm"] == arm])
            for tag in ("G1", "G2")
        }
    return dict(dispatch_total=timing, positions=details, controls=controls)


def score(folder=HERE):
    base = paired.load(HERE.parent.parent, "B.json")
    binaries = {}
    for mode in "GT":
        manifest = paired.load(HERE, mode + ".json")
        paired.require(
            all(manifest[k] == base[k] for k in ("revision", "go", "fixture_sha256", "sources")),
            "build drift",
        )
        paired.require(manifest["diagnostic"]["mode"] == mode, "bad mode")
        binaries[mode] = manifest["binary_sha256"]
    paired.require(binaries["G"] != binaries["T"], "duplicate executable")
    path, opener = evaluate.journal(folder)
    with opener(path, "rb") as f:
        rows, env = evaluate.read(map(json.loads, f), sequence=schedule, verify=validate)
    return dict(
        environment=env,
        ordinary=summarize(rows, "T"),
        diagnostic=summarize(rows, "G"),
        binaries=binaries,
        journal=paired.probe.sha(path),
        sources={
            f: paired.probe.sha(HERE / f)
            for f in (
                "protocol.md",
                "shift.py",
                "build_shift.py",
                "score_shift.py",
                "../caller/paired.py",
                "../caller/evaluate.py",
                "../prepare.py",
                "../panel.py",
            )
        },
    )


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE), indent=2))
