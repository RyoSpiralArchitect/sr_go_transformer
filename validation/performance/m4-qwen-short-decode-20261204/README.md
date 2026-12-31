# Singleton Qwen decode near 1,024 tokens on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

The preceding study measured a 10.24% increase between the first and eighth HTTP token events for the long-prefill candidate at 1,024 tokens and one client. This work repeats the two prior request histories and tests a separate optimization to the singleton Q, K and V projection schedule. The model is Qwen2.5-0.5B-Instruct with Q4-mixed weights and FP16 KV. The host uses four fixed workers. [Earlier eight-token study](../m4-qwen-http8-20261204/README.md)

## Experimental design

- **Ordinary history comparison.** Identical historical server binaries, separate cold launches and a fixed eight-input-token warmup. Each resident performs a 128- or 4,096-token primer before its 1,024-token test. Each primer has two opposing execution orders. The 128-token case also includes a fresh process running the exact baseline executable. Match all SSE output and terminal responses with #111. Compare POST to first event, first to fourth event and first to eighth event.
- **Phase diagnosis.** Rebuild the historical executables with narrow trace regions around the seven single-row model calls after the first token. Measure two matched pairs after the 128-token primer with opposite orders. Attribute joined time to Q/K/V, KV preparation, attention, output projection, FFN, vocabulary head and the remainder. These instrumented samples characterize how elapsed time is distributed. The final prompt tile starts at 992, so neither historical arm uses the candidate's grouped prompt route there. The existing three-plus-four-head FP16 attention kernel remains active on the subsequent decode steps in both arms.
- **Projection candidate.** Combine Q, K and V into four disjoint worker jobs. Each worker computes seven existing Q tiles, one K tile and one V tile. The input is shared read-only and bias, RoPE and KV writes follow a single join. The runtime guard limits this experiment to the pinned model geometry and automatic native Q4 on Darwin arm64, four fixed workers, one row, FP16 KV and an attention span of 1,024–2,047 positions. The candidate does not include the prior grouped-prompt change.

The fixed-KV screen uses the exact archived FP16 parent and greedy trajectory, including all eight logit signatures and the final KV digest. It measures seven forwards with and without a 32-token conditioning tile. In each case it requires at least six wins out of eight mixed pairs and a median paired ratio of at most 0.98. The fixed-KV B label denotes the projection candidate. The history and phase B labels denote the historical grouped-prompt experiment.

If the candidate passes fixed KV, use four balanced fresh process pairs to measure eight-token HTTP streaming at 1,024 tokens after a 128-token request. Require full output parity with #111, a first-to-eighth paired median of at most 0.98 with at least three wins, and TTFT and short controls within 5%. Use exact integer ratios for decisions. [History and frozen orders](history.py) · [Fixed-KV screen](fixed.py) · [HTTP confirmation](confirmation.py)

## Results

The historical 10.24% HTTP increase did not recur at the same magnitude. The predecessor-matched seven-gap ratio was 0.9998 after 128 tokens and 1.0230 after 4,096. The same-binary comparison after 128 tokens gave 0.9952. Both historical binaries used the existing three-plus-four-head decode route. These observations leave the original cause unresolved. [History results](history/result.json) · [All request timestamps](history/history.jsonl)

The two 128-token-primed diagnostic pairs had seven-call joined times of 130.43 → 130.42 ms and 130.88 → 131.60 ms. The elapsed model time in the A-first control included 52.48 ms for FFN, 33.60 ms for the vocabulary head, 29.68 ms for attention and 8.17 ms for Q/K/V. It locates the largest stage in this condition. The stage values include runtime scheduling and trace overhead. [A-first phase timings](phase/AB/result.json) · [B-first phase timings](phase/BA/result.json)

| Candidate against the shipped baseline | Isolated decode B/A | Post-prefill decode B/A | Fixed-KV gate |
| --- | ---: | ---: | --- |
| Grouped QKV | 0.9752 (8/8 wins) | 0.9812 (6/8 wins) | hold |
| Grouped QKV and Gate/Up | 0.9569 (7/8 wins) | 0.9459 (8/8 wins) | pass |

Both fixed-KV runs matched all logit signatures, token IDs, positions and live FP16 pages. The combined candidate also groups Gate and Up with 38 tiles from each projection per worker. Up is stored and the elementwise activation keeps the same order. Both rows in the table compare with the shipped baseline. [QKV-only screen](qkv/result.json) · [Combined screen](combined/result.json)

| Ordinary HTTP controls | TTFT B/A | First to eighth B/A | Token 2–4 gaps B/A | Gate |
| --- | ---: | ---: | ---: | --- |
| 128 tokens, one client | 1.0042 | 1.0083 | 1.0033 | pass |
| 1,024 tokens, one client | 0.9947 | 0.9701 | 0.9583 | pass |

At 1,024 tokens, the candidate improved the seven-gap window in three of four pairs. The individual ratios were 0.9874, 1.1902, 0.8854 and 0.9527. All output tokens and the full terminal responses matched #111. A separate real-model route witness recorded 24 grouped QKV and 24 grouped Gate/Up calls for each of the seven decode steps. The combined candidate is selected for the scoped production path. [Ordinary HTTP results](http/result.json) · [Route witness](witness.json) · [Release decision](decision.json)

## Reproduce

Replay the measurement archives and compare production sources at the integration revision using Python 3.10 or newer.

~~~sh
D=validation/performance/m4-qwen-short-decode-20261204
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
~~~

The history run uses the exact historical executables built by the eight-token study's predecessor. Each fixed-KV run uses the previous A resident and an independently built candidate, with manifests alongside the resident executables. Use the original Qwen snapshot, M4 and pinned Go 1.27.1 darwin/arm64 toolchain. Full Go traces and binary KV pages remain in the local run directories.

~~~sh
python3 -B -S "$D/history.py" run "$QWEN_SNAPSHOT" "$HISTORICAL_BUILDS" "$HISTORY_RUN"
python3 -B -S "$D/phase.py" stage "$PHASE_BUILDS"
python3 -B -S "$D/phase.py" build "$PHASE_BUILDS"
python3 -B -S "$D/phase.py" run "$QWEN_SNAPSHOT" "$PHASE_BUILDS" "$TRACE_RUN" --order AB --primer 128
python3 -B -S "$D/phase.py" score "$PHASE_BUILDS" "$TRACE_RUN"
~~~

Use a separate output directory for the reversed trace. For ordinary confirmation, stage the unmodified A server under the new build directory using the historical HTTP builder. The combined builder validates the rebuilt B against the checked-in manifest.

~~~sh
PREVIOUS=validation/performance/m4-qwen-decode-control-20261204
python3 -B -S "$PREVIOUS/long_http.py" build A "$HTTP_BUILDS"
python3 -B -S "$D/combined.py" http build "$HTTP_BUILDS"
python3 -B -S "$D/combined.py" http run "$QWEN_SNAPSHOT" "$HTTP_BUILDS" "$HTTP_RUN"
python3 -B -S "$D/combined.py" http score "$HTTP_RUN"
~~~

The fixed-KV collector help shows the build, run and score entry points for each candidate. The optional route probe takes the study directory, a writable scratch directory, the model snapshot and the combined fixed-KV run directory in that order.
