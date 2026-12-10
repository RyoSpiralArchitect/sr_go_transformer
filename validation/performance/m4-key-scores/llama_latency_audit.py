# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Independently audit archived Gate/Up latency; never choose a runtime.

Only the Python standard library is used. No scorer, probe, model, or subprocess
is imported or executed. All observations survive: sensitivity calculations are
labelled and cannot change the historical sum-based advancement gate.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
from statistics import median
import sys


HERE = Path(__file__).resolve().parent
PROTOCOL_URL = "https://github.com/RyoSpiralArchitect/sr_go_transformer/blob/audit/llama-gate-up-latency-20261210/validation/performance/m4-key-scores/llama-latency-protocol.md"
REFERENCE_REVISION = "3b7ede2c4e194aad86e597d2fc8f6a8a5fdd5193"
BASELINE_REVISION = "7f8c0adaaa4ece48b89fb0291aa6dc6044f06b16"
JOURNAL_SHA256 = "c624e3f2f5bbc16d7c13219280444136c65f9c65679fa67728d105e056cc90da"
RECEIPT_SHA256 = "007f4278fa90a986bd5b916c9171938f23f7461a911ec4a7fe1ef851e3b10688"
PREFIXES = (128, 1024)
SCHEDULE = (False, True, True, False, True, False, False, True)
STEPS = 7
ENDPOINTS = {
    "total": "total_ms",
    "median": "median_ms",
    "maximum": "maximum_ms",
    "without_maximum_total": "without_maximum_total_ms",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique_object(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate JSON key: " + key)
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("nonfinite JSON constant: " + value)


def _json(text):
    return json.loads(text, object_pairs_hook=_unique_object,
                      parse_constant=_invalid_constant)


def _parse_jsonl(content):
    """Reject truncated, blank, duplicate-key, and nonfinite records."""
    rows = []
    for line_number, line in enumerate(content.decode("utf-8").splitlines(), 1):
        try:
            row = _json(line)
            require(isinstance(row, dict), "event must be an object")
            rows.append(row)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"journal line {line_number}: {exc}") from exc
    require(rows, "empty journal")
    return rows


def read_jsonl(path):
    return _parse_jsonl(Path(path).read_bytes())


def _positive_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def _positive_integer(value):
    return type(value) is int and value > 0


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _quantile(sorted_values, probability):
    """Linear interpolation at (n-1)*p, also called sample quantile type 7."""
    position = (len(sorted_values) - 1) * probability
    lo = math.floor(position)
    hi = math.ceil(position)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (position - lo)


def summarize_steps(times):
    """Descriptive milliseconds; upper excess is not an identified stall."""
    require(isinstance(times, (list, tuple)) and len(times) > 0,
            "timings must be a nonempty sequence")
    require(all(_positive_number(t) for t in times), "timings must be finite positive numbers, not booleans")
    values = [t * 1000 for t in times]
    require(all(math.isfinite(t) for t in values), "timing conversion overflow")
    ordered = sorted(values)
    center = median(values)
    total = math.fsum(values)
    require(math.isfinite(total), "timing total overflow")
    upper = math.fsum(max(t - center, 0) for t in values)
    lower = math.fsum(max(center - t, 0) for t in values)
    q1, q3 = _quantile(ordered, 0.25), _quantile(ordered, 0.75)
    return dict(
        count=len(values), steps_ms=values, sorted_steps_ms=ordered,
        total_ms=total, mean_ms=total / len(values), median_ms=center,
        minimum_ms=ordered[0], maximum_ms=ordered[-1],
        maximum_steps=[i + 1 for i, t in enumerate(values) if t == ordered[-1]],
        p25_ms=q1, p75_ms=q3, iqr_ms=q3 - q1,
        mad_ms=median(abs(t - center) for t in values),
        median_component_ms=len(values) * center,
        upper_excess_ms=upper, lower_deficit_ms=lower,
        maximum_excess_ms=ordered[-1] - center,
        without_maximum_total_ms=math.fsum(ordered[:-1]),
    )


def _validate_decode(decode, prefix, vocab):
    require(isinstance(decode, dict), "decode must be an object")
    times = decode["decode_step_seconds"]
    require(isinstance(times, list) and len(times) == STEPS, "each replay must have seven steps")
    summarize_steps(times)
    for key in ("logits_sha256", "kv_sha256"):
        require(_digest(decode[key]), "invalid " + key)
    ids = decode["token_ids"]
    require(isinstance(ids, list) and len(ids) == 1 and isinstance(ids[0], list)
            and len(ids[0]) == STEPS + 1, "expected one session and eight token IDs")
    require(all(type(token) is int and 0 <= token < vocab for token in ids[0]), "invalid token ID")
    # ceil((prefix+7)/32) pages * 32 positions * K/V * KV dim * layers * FP16.
    expected_bytes = ((prefix + STEPS + 31) // 32) * 32 * 2 * 1024 * 28 * 2
    require(_positive_integer(decode["kv_payload_bytes"])
            and decode["kv_payload_bytes"] == expected_bytes, "wrong KV payload size")
    require(_positive_integer(decode["workspace_bytes"]), "invalid workspace size")
    require(not decode.get("profile_file"), "timing replay must not be CPU-profiled")


def _validate(events, receipt):
    require(isinstance(events, list) and all(isinstance(e, dict) for e in events), "invalid event panel")
    expected = ["start"] + ["measurement", "profile", "stages", "gate_trial"] * 2 + ["complete"]
    require([e.get("event") for e in events] == expected, "unexpected journal event sequence")
    start = events[0]
    require(start["format"] == "f16" and type(start["sessions"]) is int and start["sessions"] == 1,
            "expected one FP16-KV session")
    require(type(start["workers"]) is int and start["workers"] == 4, "expected four workers")
    require(start["lengths"] == list(PREFIXES)
            and all(type(p) is int for p in start["lengths"]), "wrong prefix panel")
    require(type(start["chunk_per_session"]) is int and start["chunk_per_session"] == 32,
            "wrong prefill chunk size")
    plan = start["plan"]
    require(plan["model_type"] == "llama" and plan["weight_format"] == "q4-mixed", "wrong model or weight format")
    config = plan["config"]
    for key, value in dict(dim=3072, hidden=8192, layers=28, heads=24, kv_heads=8, vocab=128256).items():
        require(type(config[key]) is int and config[key] == value, "wrong model config: " + key)
    require(receipt["revision"] == BASELINE_REVISION, "wrong baseline revision")
    require(_digest(receipt["probe_sha256"]), "invalid probe digest")
    files = receipt["files"]
    require(isinstance(files, dict) and len(files) >= 5 and
            all(isinstance(k, str) and Path(k).name == k and _digest(v) for k, v in files.items()),
            "invalid model file identities")
    require({"config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors.index.json"} <= files.keys(),
            "missing model file identities")
    for index, prefix in enumerate(PREFIXES):
        measurement, profile, stages, trial = events[1 + 4 * index:5 + 4 * index]
        require(all(type(e["prefix"]) is int and e["prefix"] == prefix
                    for e in (measurement, profile, stages, trial)), "wrong event prefix/order")
        require(profile["file"] == f"decode-{prefix}.cpu", "wrong profile identity")
        require(isinstance(stages["replays"], list) and stages["replays"], "missing separate stage replays")
        require(_digest(measurement["prompt_sha256"]), "invalid prompt digest")
        ref = measurement["decode"]
        _validate_decode(ref, prefix, config["vocab"])
        rows = trial["replays"]
        require(isinstance(rows, list) and len(rows) == 8, "expected eight chronological replays per prefix")
        for replay, (row, expected_candidate) in enumerate(zip(rows, SCHEDULE), 1):
            label = f"prefix {prefix}, replay {replay}: "
            require(isinstance(row, dict), label + "row must be an object")
            require(type(row["candidate"]) is bool and row["candidate"] == expected_candidate,
                    label + "wrong candidate flag/order")
            require(type(row["calls"]) is int and row["calls"] == (196 if expected_candidate else 0),
                    label + "wrong grouped helper call count")
            decode = row["decode"]
            _validate_decode(decode, prefix, config["vocab"])
            for field in ("logits_sha256", "kv_sha256", "token_ids", "kv_payload_bytes", "workspace_bytes"):
                require(decode[field] == ref[field], label + "reference mismatch: " + field)


def _ratios_summary(pairs, endpoint):
    ratios = [pair["ratios"][endpoint] for pair in pairs]
    by_order = {order: [pair["ratios"][endpoint] for pair in pairs if pair["order"] == order]
                for order in ("AB", "BA")}
    return dict(paired_median=median(ratios), wins=sum(r < 1 for r in ratios),
                pairs=len(pairs), ratios=ratios,
                ab=median(by_order["AB"]), ba=median(by_order["BA"]),
                order_pairs={order: len(values) for order, values in by_order.items()})


def _pair(first, second, number):
    a, b = (first, second) if first["variant"] == "A" else (second, first)
    sa, sb = a["stats"], b["stats"]
    components = dict(
        total=sb["total_ms"] - sa["total_ms"],
        median_component=STEPS * (sb["median_ms"] - sa["median_ms"]),
        upper_excess_component=sb["upper_excess_ms"] - sa["upper_excess_ms"],
        lower_deficit_component=sa["lower_deficit_ms"] - sb["lower_deficit_ms"],
    )
    components["reconstructed_total"] = math.fsum(components[key] for key in (
        "median_component", "upper_excess_component", "lower_deficit_component"))
    components["rounding_error"] = components["total"] - components["reconstructed_total"]
    return dict(
        pair=number, order=first["variant"] + second["variant"],
        a_replay=a["replay"], b_replay=b["replay"], a=sa, b=sb,
        ratios={name: sb[key] / sa[key] for name, key in ENDPOINTS.items()},
        delta_ms={name: sb[key] - sa[key] for name, key in ENDPOINTS.items()},
        decomposition_b_minus_a_ms=components,
        position_matched_step_ratios=[y / x for x, y in zip(sa["steps_ms"], sb["steps_ms"])],
        position_matched_step_delta_ms=[y - x for x, y in zip(sa["steps_ms"], sb["steps_ms"])],
    )


def audit(events, receipt):
    """Validate and describe exactly this archived two-prefix experiment."""
    try:
        _validate(events, receipt)
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError(f"incomplete or malformed archive: {exc}") from exc
    prefixes = {}
    old_gate = {}
    for index, prefix in enumerate(PREFIXES):
        event = events[4 + 4 * index]
        rows = []
        for replay, raw in enumerate(event["replays"], 1):
            rows.append(dict(replay=replay, gate_global_replay=8 * index + replay,
                             event_ordinal=5 + 4 * index,
                             variant="B" if raw["candidate"] else "A",
                             grouped_helper_calls=raw["calls"], identity_matches_reference=True,
                             stats=summarize_steps(raw["decode"]["decode_step_seconds"])))
        pairs = [_pair(rows[i], rows[i + 1], i // 2 + 1) for i in range(0, 8, 2)]
        summary = {name: _ratios_summary(pairs, name) for name in ENDPOINTS}
        # Independent reproduction of the frozen historical gate. Only SUMS
        # feed this gate; other endpoints never enter an adoption decision.
        # Preserve even the legacy floating-point addition units/order at the
        # <=0.98 boundary. fsum(milliseconds) is useful descriptively but can
        # round across that boundary. Do not import the historical scorer.
        elapsed = [sum(row["decode"]["decode_step_seconds"]) for row in event["replays"]]
        legacy_ratios = [elapsed[1] / elapsed[0], elapsed[2] / elapsed[3],
                         elapsed[4] / elapsed[5], elapsed[7] / elapsed[6]]
        legacy = dict(paired_median=median(legacy_ratios), wins=sum(r < 1 for r in legacy_ratios),
                      ab=median([legacy_ratios[0], legacy_ratios[3]]), ba=median(legacy_ratios[1:3]))
        legacy["passed"] = (legacy["paired_median"] <= 0.98 and legacy["wins"] >= 3
                            and max(legacy["ab"], legacy["ba"]) < 1)
        old_gate[str(prefix)] = legacy
        position = []
        for step in range(STEPS):
            a = [pair["a"]["steps_ms"][step] for pair in pairs]
            b = [pair["b"]["steps_ms"][step] for pair in pairs]
            ratios = [y / x for x, y in zip(a, b)]
            position.append(dict(step=step + 1, a_ms=a, b_ms=b, ratios=ratios,
                                 paired_median=median(ratios), wins=sum(r < 1 for r in ratios)))
        pooled = {variant: summarize_steps([t / 1000 for row in rows if row["variant"] == variant
                                           for t in row["stats"]["steps_ms"]]) for variant in ("A", "B")}
        pooled["total_ratio"] = pooled["B"]["total_ms"] / pooled["A"]["total_ms"]
        pooled["median_ratio"] = pooled["B"]["median_ms"] / pooled["A"]["median_ms"]
        leave_pair = {}
        for name in ENDPOINTS:
            leave_pair[name] = [dict(omitted_pair=i + 1,
                                    paired_median=median(p["ratios"][name] for j, p in enumerate(pairs) if j != i))
                                for i in range(4)]
        leave_step = []
        for step in range(STEPS):
            ratios = [math.fsum(t for i, t in enumerate(p["b"]["steps_ms"]) if i != step) /
                      math.fsum(t for i, t in enumerate(p["a"]["steps_ms"]) if i != step) for p in pairs]
            leave_step.append(dict(omitted_shared_step=step + 1, ratios=ratios, paired_median=median(ratios)))
        prefixes[str(prefix)] = dict(
            replay_count=8, pair_count=4, step_count=8 * STEPS,
            endpoint_summary=summary, replays=rows, pairs=pairs,
            by_step_position=position, pooled_steps=pooled,
            sensitivities=dict(label="Post hoc descriptions only; no filtering or gate replacement.",
                               leave_one_pair_out=leave_pair, omit_shared_step_position=leave_step),
        )
    return dict(
        schema="llama-gate-up-latency-audit-v1",
        interpretation=dict(
            ratio="candidate B / baseline A; below 1 is shorter",
            unit="milliseconds, except ratios and counts",
            replication="4 paired replays per prefix, one resident; steps are not independent replicates",
            quartiles="type 7: linear interpolation at (n-1)*p; MAD is unscaled",
            timing="sum of seven prefillBorrowed call timers, not complete replay or HTTP latency",
            decomposition="total = n*median + sum(max(t-median,0)) - sum(max(median-t,0))",
            causal_limit="median is observed central latency, not pure compute; excess and maxima do not identify OS stalls",
            tails="seven-step maxima and spreads are descriptive; no population p95/p99 or tail attribution",
            chronology="journal and replay ordinals only; no per-step timestamps, PID or resident ID in archive",
            identity="recorded SHA-256 equality and token IDs verified; original tensors not re-executed",
            calls="calls counts grouped helper invocations; baseline 0 does not mean zero worker dispatches",
            profiles="CPU and stage profiles are different replays, not traces of a slow gate_trial step",
            selection="No production selection; the frozen total-based advancement gate remains authoritative",
        ),
        original_gate=dict(endpoint="sum of seven step seconds",
                           evaluation_scope="frozen rule evaluated on supplied observations; not a new adoption decision",
                           arithmetic="built-in sum of raw seconds, preserving historical floating-point boundaries",
                           by_prefix=old_gate,
                           all_prefixes_pass=all(score["passed"] for score in old_gate.values())),
        prefixes=prefixes,
    )


def analyze_archive(journal_path=HERE / "llama/s1.jsonl", receipt_path=HERE / "llama/result.json"):
    journal_path, receipt_path = Path(journal_path), Path(receipt_path)
    # Parse and hash the same snapshots even if a caller changes a file while
    # the audit is running. Provenance must describe the analyzed bytes.
    journal_bytes, receipt_bytes = journal_path.read_bytes(), receipt_path.read_bytes()
    receipt = _json(receipt_bytes)
    report = audit(_parse_jsonl(journal_bytes), receipt)
    journal_sha = hashlib.sha256(journal_bytes).hexdigest()
    receipt_sha = hashlib.sha256(receipt_bytes).hexdigest()
    report["provenance"] = dict(
        reference_revision=REFERENCE_REVISION, baseline_revision=receipt["revision"],
        journal_sha256=journal_sha, receipt_sha256=receipt_sha,
        inputs_match_reference=dict(journal=journal_sha == JOURNAL_SHA256, receipt=receipt_sha == RECEIPT_SHA256),
        model_files_sha256=receipt["files"], probe_sha256=receipt["probe_sha256"],
    )
    return report


def render_steps_csv(report):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["prefix", "pair", "order", "replay", "gate_global_replay", "event_ordinal",
                     "variant", "step", "milliseconds", "is_maximum"])
    for prefix, panel in report["prefixes"].items():
        for row in panel["replays"]:
            pair = panel["pairs"][(row["replay"] - 1) // 2]
            for step, value in enumerate(row["stats"]["steps_ms"], 1):
                writer.writerow([prefix, pair["pair"], pair["order"], row["replay"], row["gate_global_replay"],
                                 row["event_ordinal"], row["variant"], step, f"{value:.6f}",
                                 step in row["stats"]["maximum_steps"]])
    return output.getvalue()


def render_markdown(report):
    reference_inputs = ("provenance" in report and
                        all(report["provenance"]["inputs_match_reference"].values()))
    lines = ["# Archived Llama Gate/Up latency audit", "",
             "Descriptive audit of all eight supplied pairs. No new M4 measurement. "
             "The historical advancement gate and production selection are unchanged.", ""]
    if "provenance" in report:
        prov = report["provenance"]
        lines += [f"Reference archive: `{prov['reference_revision']}`.", "",
                  f"Journal SHA-256: `{prov['journal_sha256']}`.", "",
                  f"Receipt SHA-256: `{prov['receipt_sha256']}`.", "",
                  f"Both inputs match the reference bytes: **{all(prov['inputs_match_reference'].values())}**.", ""]
    lines += ["## Separate endpoints", "", "Every ratio is candidate B / baseline A. "
              "Aggregation is the median of the four pair ratios, not a ratio of pooled totals.", "",
              "| Prefix | Endpoint | Paired median B/A | B shorter | AB median | BA median |",
              "| --- | --- | ---: | ---: | ---: | ---: |"]
    for prefix, panel in report["prefixes"].items():
        for endpoint in ("total", "median", "maximum"):
            score = panel["endpoint_summary"][endpoint]
            lines.append(f"| {prefix} | {endpoint} | {score['paired_median']:.9f} | {score['wins']}/4 | "
                         f"{score['ab']:.9f} | {score['ba']:.9f} |")
    lines += ["", "## Pair distributions", "", "All times are milliseconds. A and B are identified by variant, "
              "even in BA pairs. Maxima are observations from seven steps, not population tail quantiles.", "",
              "| Prefix | Pair | Order | A total | B total | A median | B median | Median B/A | A max | B max |",
              "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for prefix, panel in report["prefixes"].items():
        for pair in panel["pairs"]:
            a, b = pair["a"], pair["b"]
            lines.append(f"| {prefix} | {pair['pair']} | {pair['order']} | {a['total_ms']:.6f} | {b['total_ms']:.6f} | "
                         f"{a['median_ms']:.6f} | {b['median_ms']:.6f} | {pair['ratios']['median']:.9f} | "
                         f"{a['maximum_ms']:.6f} | {b['maximum_ms']:.6f} |")
    lines += ["", "## Exact descriptive decomposition", "",
              "For median m, U = sum(max(t-m,0)) and L = sum(max(m-t,0)); total = 7m + U - L. "
              "All following changes are B minus A, in milliseconds. U is an upper spread measure; "
              "it is not measured OS delay or identified time wasted.", "",
              "| Prefix | Pair | Total change | 7 × median change | Upper excess change | Negative lower deficit change |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for prefix, panel in report["prefixes"].items():
        for pair in panel["pairs"]:
            d = pair["decomposition_b_minus_a_ms"]
            lines.append(f"| {prefix} | {pair['pair']} | {d['total']:+.6f} | {d['median_component']:+.6f} | "
                         f"{d['upper_excess_component']:+.6f} | {d['lower_deficit_component']:+.6f} |")
    lines += ["", "## Replay chronology and every step", "",
              "The replay ordinal counts Gate/Up replays only. Other measurements, CPU profiles, stage replays, "
              "and additional prefill occurred between panels. There are no wall-clock timestamps to reconstruct gaps. "
              "Step order is preserved below; JSON also contains sorted values, quartiles and MAD.", "",
              "| Prefix | Pair/order | Gate replay | Variant | Step 1 | Step 2 | Step 3 | Step 4 | Step 5 | Step 6 | Step 7 |",
              "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for prefix, panel in report["prefixes"].items():
        for row in panel["replays"]:
            pair = panel["pairs"][(row["replay"] - 1) // 2]
            values = " | ".join(f"{t:.6f}" for t in row["stats"]["steps_ms"])
            lines.append(f"| {prefix} | {pair['pair']}/{pair['order']} | {row['gate_global_replay']} | "
                         f"{row['variant']} | {values} |")
    lines += ["", "## Post hoc sensitivity, without deleting observations", "",
              "Remove one maximum from each arm symmetrically (six remaining steps), and separately leave out "
              "each pair. These alternative summaries cannot replace the frozen endpoint. JSON additionally "
              "contains every matched-position omission and position-matched ratio.", "",
              "| Prefix | Symmetric remove-one-max total ratio | Leave-one-pair-out total range | Leave-one-pair-out median range |",
              "| --- | ---: | ---: | ---: |"]
    for prefix, panel in report["prefixes"].items():
        loo = panel["sensitivities"]["leave_one_pair_out"]
        ranges = []
        for key in ("total", "median"):
            values = [v["paired_median"] for v in loo[key]]
            ranges.append(f"{min(values):.9f}–{max(values):.9f}")
        lines.append(f"| {prefix} | {panel['endpoint_summary']['without_maximum_total']['paired_median']:.9f} | "
                     f"{ranges[0]} | {ranges[1]} |")
    gate_heading = "Historical gate" if reference_inputs else "Frozen rule evaluated on supplied data"
    lines += ["", "## " + gate_heading, "",
              "The original rule requires sum-based paired median B/A ≤ 0.98, at least 3/4 faster pairs, "
              "and both AB and BA medians < 1 at both prefixes, with exact outputs and the grouped-call checks. "
              "It advances only to ordinary confirmation, never directly to production. "
              "Its original sum-of-seconds arithmetic is retained, including rounding at the threshold.", ""]
    if not reference_inputs:
        lines += ["These gate values apply to the supplied data, whose identity as the reference archive "
                  "has not been confirmed. They do not change the historical failed advancement result.", ""]
    for prefix, score in report["original_gate"]["by_prefix"].items():
        lines.append(f"- {prefix}: **{'pass' if score['passed'] else 'fail'}**.")
    lines += [f"- Both prefixes: **{'pass' if report['original_gate']['all_prefixes_pass'] else 'fail'}**.", "",
              "## Interpretation limits", ""]
    for key in ("replication", "timing", "causal_limit", "tails", "identity", "calls", "profiles", "selection"):
        lines.append("- " + report["interpretation"][key] + ".")
    if reference_inputs:
        lines += ["", "The matched median aggregates do not establish a constant 2.2% compute speedup. "
                  "At 1,024 tokens, pair 4's baseline median is elevated across multiple steps; "
                  "at 128 tokens, candidate maxima are longer in three of four pairs. "
                  "Neither observation identifies dispatch, memory traffic, or OS scheduling as the cause."]
    lines += ["", f"The next experiment is specified in [llama-latency-protocol.md]({PROTOCOL_URL}).", ""]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, default=HERE / "llama/s1.jsonl")
    parser.add_argument("--receipt", type=Path, default=HERE / "llama/result.json")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--output-dir", type=Path, help="create a NEW directory containing audit.json, audit.md, steps.csv")
    args = parser.parse_args(argv)
    try:
        report = analyze_archive(args.journal, args.receipt)
        encoded = json.dumps(report, indent=2, allow_nan=False) + "\n"
        markdown = render_markdown(report)
        if args.output_dir is None:
            print(markdown if args.format == "markdown" else encoded, end="")
        else:
            args.output_dir.mkdir(parents=True, exist_ok=False)
            (args.output_dir / "audit.json").write_text(encoded, encoding="utf-8")
            (args.output_dir / "audit.md").write_text(markdown, encoding="utf-8")
            (args.output_dir / "steps.csv").write_text(render_steps_csv(report), encoding="utf-8")
            print(f"Wrote {args.output_dir}/audit.json, audit.md, steps.csv")
    except (ValueError, TypeError, KeyError, OSError, OverflowError) as exc:
        print(f"latency audit failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
