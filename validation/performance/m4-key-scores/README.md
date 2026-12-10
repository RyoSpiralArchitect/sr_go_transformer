# Attention key scores and Llama projection timing on Apple M4

## Qwen2.5-0.5B-Instruct

On #116 with four fixed workers, Q4-mixed weights and FP16 KV, eight timed seven-forward replays from an identical 1,024-token prefix measured **14.25 ms for keys, 3.32 ms for softmax and 1.41 ms for values** in the four-query subgroup of KV head zero across 24 layers. Joined attention took 20.70 ms and complete decode 100.45 ms. Each subgroup interval measures a single lane executing concurrently with the others. [Baseline profile](profile/result.json)

The candidate packs query dimensions across heads once per subgroup, includes packing in the timed interval, and uses vector fused multiply-add in ascending dimension order. The build pins preserve the candidate source. [Protocol](protocol.md) · [Revisions](candidate.json)

| Measurement | Candidate/baseline paired median | Faster pairs |
| --- | ---: | ---: |
| Fixed KV, 1,024 prefix, one session | 0.9761 | 6/8 |
| Fixed KV, 1,024 prefix, two sessions | 0.9782 | 3/4 |
| Ordinary HTTP first to eighth token, 1,024 prefix | 1.0049 | 2/4 |
| Ordinary HTTP first to eighth token, 128 prefix | 1.0402 | 1/4 |

Full fixed-KV logits, token IDs, cursors and live cache matched. HTTP text and token events matched the reference. The ordinary 1,024-token comparison missed its adoption threshold, so the release selects #116. [Fixed-KV results](fixed/result.json) · [HTTP results](http/result.json) · [Decision](decision.json)

## Llama 3.2 3B

This run used a local 28-layer Llama with 24 query heads and eight KV heads, identified by the hashes in the results. Stage timings cover seven forwards after 128- and 1,024-token prefixes with one and two sessions. The Gate/Up experiment uses the same packed Q4 matrices and compares dispatching both projections through one four-worker join against separate dispatch. Every candidate replay executed 196 grouped calls and matched the reference logits, generated IDs and KV. Singleton elapsed time was 7.36% shorter at 1,024 tokens (4/4 pairs), and 0.22% shorter at 128 (2/4). The 128-token result missed the prespecified requirement to advance. [Llama protocol](llama-protocol.md) · [Stage timings and model hashes](llama/result.json) · [Gate/Up pairs](llama/gate-result.json)

## Independent Llama latency audit

The [offline audit](llama_latency_audit.py) reads all eight archived Gate/Up
pairs directly, without importing the historical scorer or running inference.
It keeps sum, step median, maximum, order and every step position separate.
It validates complete panels, source identities, grouped helper counts and
recorded logit/KV/token equality, and records the hashes of the exact bytes
analyzed. JSON includes sorted and chronological distributions, quartiles,
MAD, paired ratios, order strata and explicitly post hoc sensitivity views;
CSV preserves all 112 timed steps.

The median-of-paired-step-median ratios are 0.977857457 at 128 tokens and
0.978073656 at 1,024 tokens (4/4 shorter at both). These similar aggregates
do not identify a uniform 2.2% compute improvement: at 128, candidate maxima
are longer in 3/4 pairs, and the fourth 1,024-token pair has an elevated
baseline median across several steps. The audit's exact descriptive
decomposition, `sum = 7*median + upper excess - lower deficit`, does not label
either spread term as an OS stall. The original sum-based rule, its exact
floating-point arithmetic and its failed two-prefix advancement result remain
unchanged.

- [Complete audit report](llama-latency-audit/audit.md)
- [Machine-readable audit](llama-latency-audit/audit.json)
- [Every step in chronological order](llama-latency-audit/steps.csv)
- [Prospective typical/tail protocol and mechanism controls](llama-latency-protocol.md)

Run from the repository root with Python's standard library only:

~~~sh
python3 -B -S validation/performance/m4-key-scores/llama_latency_audit.py --format markdown
python3 -B -S -m unittest discover -s validation/performance/m4-key-scores -v
python3 -B -S validation/performance/m4-key-scores/llama_latency_audit.py --output-dir runs/llama-latency-audit-NEW
~~~

The first command only prints; the last requires a new destination and refuses
to overwrite it. `--journal` and `--receipt` support alternate compatible
inputs; their hashes are compared with the reference archive, and applying
the frozen rule to altered data does not rewrite the historical result. The
future protocol is a design: its new M4 runner and diagnostic instrumentation
still need implementation and a frozen build before acquisition. This change
adds no new hardware performance observations or production-runtime changes.

## Replay

Run the archive tests from the repository root. For a fresh M4 run use Go 1.27.1 and new output directories. The Qwen comparison accepts the same fixed-KV and HTTP build, run and score arguments as the [value-pass comparison](../m4-seven-kv-values-20261208/README.md).

~~~sh
D=validation/performance/m4-key-scores
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")"
python3 -B -S "$D/profile_driver.py" "$QWEN_SNAPSHOT" "$CANONICAL_SNAPSHOTS" "$PROFILE_OUT"
python3 -B -S "$D/llama.py" "$LLAMA_SNAPSHOT" "$LLAMA_OUT"
~~~
