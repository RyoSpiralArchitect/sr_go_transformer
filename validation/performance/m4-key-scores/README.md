# Attention key scores and Llama projection timing on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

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

## Replay

Run the archive tests from the repository root. For a fresh M4 run use Go 1.27.1 and new output directories. The Qwen comparison accepts the same fixed-KV and HTTP build, run and score arguments as the [value-pass comparison](../m4-seven-kv-values-20261208/README.md).

~~~sh
D=validation/performance/m4-key-scores
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")"
python3 -B -S "$D/profile_driver.py" "$QWEN_SNAPSHOT" "$CANONICAL_SNAPSHOTS" "$PROFILE_OUT"
python3 -B -S "$D/llama.py" "$LLAMA_SNAPSHOT" "$LLAMA_OUT"
~~~
