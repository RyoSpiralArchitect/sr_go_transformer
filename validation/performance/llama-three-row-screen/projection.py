# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay each independent synthetic Q4 screen in its original order."""
from collections import defaultdict
from statistics import median

from export_probes import require

# Input width x output width, invocations per sample, linear maps per layer.
SHAPES = {"3072x8192": (12, 2), "8192x3072": (12, 1),
          "3072x3072": (32, 2), "3072x1024": (96, 2)}
ORDERS = {"split": ("RDHT", (0, 1, 3, 2)), "wide": ("RDHABF", (0, 1, 5, 2, 4, 3))}


def schedule(name, checking):
    arms, indices = ORDERS[name]
    for shape in SHAPES:
        for i in range(-1, 0 if checking else 24):
            order = arms if i < 0 else [arms[(j + i) % len(arms)] for j in indices]
            for arm in order:
                yield shape, i, arm


def read(name, rows, gold, checking):
    table = defaultdict(list)
    for (shape, i, arm), row in zip(schedule(name, checking), rows, strict=True):
        n = 2 if arm == "R" else 3
        require((shape, i, arm, n) == (row["shape"], row["round"], row["arm"], row["rows"]),
                "Q4 execution order")
        require(row["checked_alloc"] is checking and row["alloc"] == 0, "Q4 allocation")
        digest = row["digest"]
        require(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
                and digest == gold.setdefault((shape, n), digest)
                and row["pair"] == gold[shape, 2], "Q4 row mismatch")
        reps = 1 if checking else SHAPES[shape][0]
        require(row["reps"] == reps and type(row["ns"]) is int and row["ns"] > 0
                and type(row["cpu_us"]) is int and row["cpu_us"] > 0, "Q4 clock")
        if i >= 0:
            table[shape, arm].append((row["ns"] / reps / 1e6, row["cpu_us"] / reps / 1e3))
    return table


def stats(times, reference):
    ratios = [x[0] / y[0] for x, y in zip(times, reference, strict=True)]
    require(len(ratios) == 24, "missing round")
    return dict(ms=median(x[0] for x in times), ratio=median(ratios),
                wins=sum(v < 1 for v in ratios),
                first=median(ratios[:12]), second=median(ratios[12:]),
                cpu=median(x[1] / y[1] for x, y in zip(times, reference, strict=True)))


def passes(total, shapes, ref):
    half = max(total["first"], total["second"])
    worst = max(v["ratio"] for v in shapes.values())
    if ref == "R":
        return total["ratio"] <= 1.10 and half <= 1.15 and total["cpu"] <= 1.15 and worst <= 1.20
    if ref == "D":
        return (total["ratio"] <= .93 and total["cpu"] <= .93
                and total["wins"] >= 18 and half < .97 and worst <= 1.03)
    return (total["ratio"] <= .96 and total["cpu"] <= .97
            and total["wins"] >= 17 and half < 1 and worst <= 1.03)


def score(name, run, gold):
    checks = run["allocations"]
    require(set(checks) == {"go1.27.1", "go1.22.12"}, "compiler coverage")
    for rows in checks.values():
        read(name, rows, gold, True)
    table = read(name, run["rows"], gold, False)

    def weighted(arm):
        return [tuple(sum(table[s, arm][r][i] * w for s, (_, w) in SHAPES.items())
                      for i in range(2)) for r in range(24)]

    candidates, refs, primary = ("HT", "DR", "D") if name == "split" else ("ABF", "DRH", "H")
    results, eligible = {}, []
    for arm in ORDERS[name][0]:
        results[arm] = {}
        for ref in refs:
            total = stats(weighted(arm), weighted(ref))
            per = {s: stats(table[s, arm], table[s, ref]) for s in SHAPES}
            ok = arm in candidates and passes(total, per, ref)
            results[arm][ref] = dict(total=total, shapes=per, eligible=ok)
            if ref == primary and ok:
                eligible.append((total["ratio"], arm))
    choice = min(eligible)[1] if eligible else None
    promote = bool(choice and all(results[choice][ref]["eligible"] for ref in refs))
    return dict(metrics=results, choice=choice, model_gate=promote)
