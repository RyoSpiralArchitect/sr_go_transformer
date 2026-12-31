# Qwen singleton FFN on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

This study starts from #113 on Qwen2.5-0.5B-Instruct, Q4-mixed with four fixed workers and FP16 KV. Both runtime arms consume identical archived KV and seven fixed decode inputs at the 1,024-token checkpoint. The candidate moves SwiGLU into the existing Qwen Gate/Up worker jobs. Each worker writes its own Gate and Up range, applies the same formula to those elements, then joins before Down reads the complete Gate vector. [Frozen conditions](protocol.md)

## Stage diagnosis

Eight timed replays in a dedicated diagnostic build separate the seven-forward windows. The full logits, token IDs and final KV match the archived trajectory. Per-stage medians are descriptive and include the elapsed worker joins where applicable.

| Interval | Median per seven calls |
| --- | ---: |
| Full decode | 234.32 ms |
| Gate and Up | 63.52 ms |
| SwiGLU | 7.14 ms |
| Down | 37.10 ms |
| Attention | 64.67 ms |
| Output head | 37.24 ms |

SwiGLU represents a median 3.16% of the measured decoder window. Ideal four-way division of this serial interval would save about 2.37% of that window if everything else contributed the same time. The diagnostic assigns the projection and activation separate timers. The adoption timings use ordinary builds. [Stage durations](profile/result.json) · [Raw observations](profile/phase.jsonl)

## Candidate decision

The ordinary fixed-KV sweep selects the shipped #113 runtime. For one session, worker-side SwiGLU gave a 0.9591 median ratio over eight mixed pairs and won four of them. With A measured first the median was 0.8633. With B first it was 1.1083. Same-arm second-over-first ratios were 1.1874 for A and 0.9331 for B. The two-session control median was 1.0171. Full outputs matched in both cells. The wins and order criteria missed, so the ordinary HTTP follow-up was gated off. [Fixed-KV raw data](fixed/fixed.jsonl) · [Fixed-KV result](fixed/result.json) · [Release decision](decision.json)

A second diagnostic switched only the activation placement in the same resident executable. It used six owner-first pairs, six worker-first pairs and four same-mode pairs. The paired median was 0.9677 with eight wins. The medians by order were 0.9184 and 0.9945. The warmup and both arms preserved exact logits, token IDs and KV. The same-resident finding describes placement under these conditions and is independent of the failed ordinary build screen. [Placement result](placement/result.json) · [Placement journal](placement/placement.jsonl)

## Replay

Use Python 3.10 or newer. From a full checkout, resolve the original integration revision from the tracked decision.

~~~sh
D=validation/performance/m4-qwen-ffn-20261208
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
~~~

Fresh measurements use the pinned model snapshot, M4 and Go 1.27.1 darwin/arm64. The stage probe uses the canonical snapshot files from the #113 fixed-KV collector. Use new output directories. Collect and score fixed-KV timings before considering ordinary HTTP.

~~~sh
python3 -B -S "$D/phase.py" run "$QWEN_SNAPSHOT" "$CANONICAL_SNAPSHOTS" "$PROFILE_RUN"
python3 -B -S "$D/compare.py" fixed build "$FIXED_BUILDS"
python3 -B -S "$D/compare.py" fixed run "$QWEN_SNAPSHOT" "$FIXED_BUILDS" "$FIXED_RUN"
python3 -B -S "$D/compare.py" fixed score "$FIXED_RUN"
~~~

Run the same-resident diagnostic after the ordinary fixed-KV comparison.

~~~sh
python3 -B -S "$D/placement.py" run "$QWEN_SNAPSHOT" "$FIXED_RUN/snapshots" "$PLACEMENT_RUN"
python3 -B -S "$D/placement.py" score "$PLACEMENT_RUN"
~~~
