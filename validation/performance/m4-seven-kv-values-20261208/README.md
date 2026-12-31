# NEON value accumulation for shared FP16 attention on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

The existing three-plus-four-head path widens the value plane of each FP16 KV page and weights it with the normalized scores. The candidate handles eight output dimensions per stripe in NEON and reuses the widened values across heads. Each dimension still accumulates tokens in ascending order using the fused FP32 arithmetic from the Darwin arm64 Go kernel. The score pass, softmax and worker assignment remain the same. Dispatch uses the existing shared attention route, with the NEON value pass limited to lengths 1,024–2,048. [Protocol](protocol.md)

## Results

Qwen2.5-0.5B-Instruct, Q4-mixed, FP16 KV, four workers on Apple M4. The ratios are medians of matched candidate/baseline pairs.

| Measurement | Paired median B/A | Faster pairs | Outcome |
| --- | ---: | ---: | --- |
| Fixed KV, 1,024-token prefix, one session | 0.9124 | 7/8 | Pass |
| Fixed KV, 1,024-token prefix, two sessions | 0.9129 | 4/4 | Pass |
| HTTP first to eighth token, 1,024-token prefix | 0.8947 | 4/4 | Pass |
| HTTP first to eighth token, 128-token prefix | 1.0381 | 1/4 | Within 5% guard |

In the one-session fixed-KV comparison the order medians were 0.8941 and 0.9130. The same-arm ratios were 1.0332 for the baseline and 0.6933 for the candidate, indicating timing variability even within one arm. All seven-step replays matched the complete logits, token IDs, cursor and live FP16 KV. [Fixed-KV result](fixed/result.json) · [Journal](fixed/fixed.jsonl)

Ordinary HTTP at 1,024 tokens produced first-to-eighth order medians of 0.8676 and 0.9062. Time to first token was 0.9847 times baseline at 1,024 and 1.0195 at 128. Both prefixes returned the same events and complete output as the reference HTTP study. The 128-token control is outside the NEON value-pass range. Both screens select the candidate. [HTTP result](http/result.json) · [Journal](http/http.jsonl) · [Decision](decision.json)

## Replay

```sh
D=validation/performance/m4-seven-kv-values-20261208
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
```

Fresh measurements use Go 1.27.1 on Darwin arm64 and the pinned Qwen snapshot. Use new output directories and run the HTTP phase only after the fixed-KV screen passes. The HTTP collector checks rebuilt binary manifests against the archived identities.

```sh
python3 -B -S "$D/compare.py" fixed build "$FIXED_BUILDS"
python3 -B -S "$D/compare.py" fixed run "$QWEN_SNAPSHOT" "$FIXED_BUILDS" "$FIXED_RUN"
python3 -B -S "$D/compare.py" fixed score "$FIXED_RUN"
python3 -B -S "$D/compare.py" http build "$HTTP_BUILDS"
python3 -B -S "$D/compare.py" http run "$QWEN_SNAPSHOT" "$HTTP_BUILDS" "$HTTP_RUN"
python3 -B -S "$D/compare.py" http score "$HTTP_RUN"
```
