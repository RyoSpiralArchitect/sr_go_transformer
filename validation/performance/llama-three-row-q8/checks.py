# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check all stream outputs and clocks against the admission references."""
from hashlib import sha256
import json
from statistics import median

import study


def need(v, msg):
    if not v:
        raise ValueError(msg)


def positive(x):
    return type(x) is int and x > 0


def valid(d):
    return isinstance(d, str) and len(d) == 64 and all(c in "0123456789abcdef" for c in d)


def setup(row, inputs):
    need(row["version"] == "go1.27.1" and positive(row["load"]) and positive(row["rss"])
         and row["prompt"] == inputs["A1024"]["ids"], "model setup")


def slots(rows):
    need(len(rows) == 4, "slot inventory")
    for j, r in enumerate(rows):
        need((r["active"], r["wide"]) == divmod(j, 2), "slot order")
        need(positive(r["scratch"]) and r["scratch"] == rows[0]["scratch"], "slot memory")
        need(len(r["slot"]) == 4 and all(valid(i) for i in r["slot"]) and
             r["slot"] == rows[0]["slot"] and r["slot"][2] != r["slot"][3], "slot parity")


def compare(row, case, bits, ref):
    import screen
    need(row["Case"] == case, "wrong case")
    order, arm = case["Order"], case["Arm"]
    cap = 1 if case["Group"] == "default" else 2
    count = study.VECTORS.get(order, 0) if cap == 2 else 0
    common = 7 if cap == 1 else 0
    wide = count if arm == "P" else 0
    need(row["Cap"] == cap and row["Wide"] == wide and row["Mixed"] == common + wide,
         "unexpected cap, two- or three-row Q8 dispatch")
    if bits:
        need(row["Captured"] == count and
             (valid(row["Activation"]) if count else row["Activation"] == ""), "activation count")
    else:
        need(all(k not in row for k in ("Captured", "Activation", "Probe")), "instrumented actor")
    # The earlier screen named its arms for the cap. Translate only that
    # label and its two-row counter, after independently verifying both.
    historical = dict(case, Arm=("P" if cap == 2 else "D"))
    baseline = dict(row, Case=historical, Mixed=row["Mixed"] - row["Wide"])
    return screen.check_row(baseline, historical, bits, *ref)


def numerical(rows, ref):
    setup(rows[0], ref[0])
    slots(rows[1:5])
    captures, routes = {}, {}
    streams = 0
    for row, case in zip(rows[5:], study.plan("bits"), strict=True):
        compare(row, case, True, ref)
        order, arm = case["Order"], case["Arm"]
        streams += len(order)
        routes.setdefault(arm, [0, 0])
        routes[arm][0] += row["Mixed"] - row["Wide"]
        routes[arm][1] += row["Wide"]
        n = row["Captured"]
        if n:
            value = dict(Order=order, Activation=row["Activation"],
                         Logits=row["Probe"][0]["Logits"][1:1+n])
            need(captures.setdefault(order, value) == value, "input or logit drift")
    need(list(captures) == list(study.VECTORS) and streams == 42 and
         routes == {"D": [14, 0], "P": [14, 20]}, "capture or route inventory")
    return list(captures.values())


def private_inputs(folder, captures):
    files = []
    for c in captures:
        name = c["Order"]
        b = (folder / (name + ".bin")).read_bytes()
        n = study.VECTORS[name]
        need(len(b) == n * 12288 and sha256(b).hexdigest() == c["Activation"], "input hash")
        files.extend(sha256(b[i:i+12288]).hexdigest() for i in range(0, len(b), 12288))
    return files


def summary(pairs, offset=0):
    d, p = [a for a, _ in pairs], [b for _, b in pairs]
    ratios = [b / a for a, b in pairs]
    half = len(ratios) // 2
    return dict(D=median(d), P=median(p), ratio=median(ratios),
                wins=sum(v < 1 for v in ratios), first=median(ratios[:half]),
                second=median(ratios[half:]),
                DP=median(x for i, x in enumerate(ratios) if study.CROSS[(i + offset) % 4] == "DP"),
                PD=median(x for i, x in enumerate(ratios) if study.CROSS[(i + offset) % 4] == "PD"),
                ratios=ratios)


def isolated(rows, ref, captures, vectors):
    setup(rows[0], ref[0])
    proof = rows[1]
    expected = [v for file in captures for v in file["Logits"]]
    need(len(vectors) == 20 and all(valid(v) for v in vectors) and proof["vectors"] == vectors and
         proof["verified"] == expected, "replay parity")
    need(proof["workers"] == proof["ps"] == 4 and len(proof["alloc"]) == 2 and
         0 <= proof["alloc"][1] <= proof["alloc"][0], "allocation or worker budget")
    signature = sha256(json.dumps(expected, separators=(",", ":")).encode()).hexdigest()
    need(len(rows) == 52, "replay count")
    elapsed, cpu = [], []
    for i in range(-1, 24):
        pair = {}
        order = study.CROSS[i % 4] if i >= 0 else "DP"
        for k, arm in enumerate(order):
            row = rows[4 + 2*i + k]
            need(row["round"] == i and row["arm"] == arm and row["first"] == max(0, i) % 20 and
                 row["calls"] == 20 and row["digest"] == signature, "wrong crossed order or outputs")
            need(positive(row["ns"]) and positive(row["cpu"]) and positive(row["rss"]),
                 "invalid clocks")
            pair[arm] = row
        if i >= 0:
            elapsed.append(tuple(pair[a]["ns"] / 20e6 for a in "DP"))
            cpu.append(tuple(pair[a]["cpu"] / 20e6 for a in "DP"))
    wall, proc = summary(elapsed), summary(cpu)
    misses = [k for k, v in (("elapsed", wall["ratio"] <= .97), ("cpu", proc["ratio"] <= .97),
                             ("wins", wall["wins"] >= 18), ("first", wall["first"] < 1),
                             ("second", wall["second"] < 1)) if not v]
    return dict(elapsed_ms=wall, cpu_ms=proc, missed=misses, alloc=proof["alloc"],
                rss_bytes=max(r["rss"] for r in rows[2:]), distinct_inputs=len(set(vectors)))


def actor(rows, ref):
    setup(rows[0], ref[0])
    groups = {g: {} for g in study.GROUPS}
    for row, case in zip(rows[1:], study.plan("actor"), strict=True):
        stats = compare(row, case, False, ref)
        group, i, arm = case["Group"], case["Round"], case["Arm"]
        if group == "warm":
            continue
        lead, follow = row["Times"]
        stats.pop("skew")
        if not follow:
            del stats["follow"]
        else:
            stats["follow_last"] = follow[-1] / 1e6
        gaps = [(b-a)/1e6 for a, b in zip(lead, lead[1:])]
        for j, t in enumerate(gaps):
            stats["gap" + str(j+1)] = t
        stats["early"] = (lead[4] - lead[0]) / 1e6
        stats["late"] = (lead[7] - lead[4]) / 1e6
        groups[group].setdefault(i, {})[arm] = stats
    results, issues = {}, []
    for j, (group, pairs) in enumerate(groups.items()):
        need(list(pairs) == list(range(8)), "actor coverage")
        scores = {}
        for key in pairs[0]["D"]:
            ordered = [(p["D"][key], p["P"][key]) for p in pairs.values()]
            scores[key] = summary(ordered, offset=j)
        results[group] = scores
        limits = dict(lead=1.05, lead_last=1.05, last=1.05, lead_gap=1.10, gap=1.10)
        primary = {"eight": "early", "bos": "lead_span"}.get(group)
        if "follow" in scores:
            limits.update(follow=1.0 if primary else 1.05, follow_last=1.05)
        if primary:
            s = scores[primary]
            limits[primary] = .98
            for k, ok in (("wins", s["wins"] >= 6), ("first", s["first"] < 1),
                          ("second", s["second"] < 1)):
                if not ok:
                    issues.append(group + "/" + primary + "/" + k)
        else:
            limits["lead_span"] = 1.05
        issues.extend(group + "/" + k for k, v in limits.items() if scores[k]["ratio"] > v)
    return dict(ms=results, missed=issues)
