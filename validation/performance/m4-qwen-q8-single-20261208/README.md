# Single-row Qwen Q8 head on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

Qwen2.5-0.5B-Instruct uses a 151,936 by 896 Q8 vocabulary projection under Q4-mixed inference. This study applies the dedicated one-row, four-output NEON kernel from the earlier Llama investigation to that geometry. Four vocabulary outputs reuse each activation load, with the same FP32 FMA order, pairwise reduction and block scales per output. The route selects one requested logits row and four fixed workers. A request can reach it during either decode or prefill. [Earlier Llama head study](../m4-q8-head-single-20261202/README.md) · [Protocol](protocol.md)

## Results

| Comparison | Paired B/A | Faster pairs |
| --- | ---: | ---: |
| Fixed KV, 1,024 tokens, one session | 0.8689 | 8/8 |
| Fixed KV, 1,024 tokens, two sessions | 1.0027 | 1/4 |
| HTTP first to eighth token, 128 input tokens | 0.8849 | 4/4 |
| HTTP first to eighth token, 1,024 input tokens | 0.8811 | 4/4 |

The fixed-KV replays matched all full-logit hashes, generated IDs, final positions and live KV. Ordinary HTTP matched all eight SSE events and the terminal JSON with the #111 outputs. Time to the first HTTP token at 128 and 1,024 tokens had paired ratios of 0.9963 and 0.9979. The time from POST to the eighth token had paired ratios of 0.9887 and 0.9972. The head receives the speedup once per output row, which accounts for a much smaller share of total latency when prompt compute dominates. [Fixed-KV results](fixed/result.json) · [HTTP results](http/result.json)

The route probe observed 75,968 → 37,984 native call sites in each of seven one-session projections. Two sessions still used 75,968 pair calls per two-row projection on both arms. Both timed phases passed, selecting the candidate. [Dispatch witness](witness.json) · [Decision](decision.json)

## Reproduce

The archived comparisons and selected source tree can be verified offline with Python 3.10 or newer.

~~~sh
D=validation/performance/m4-qwen-q8-single-20261208
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
~~~

Fresh timing requires the pinned Go 1.27.1 darwin/arm64 toolchain, Apple M4 and the pinned Qwen model snapshot. Use new output directories. The runners verify the source revisions, model and observable outputs. The ordinary build command verifies both executable manifests on rebuild. The instrumented route probe counts native call sites outside the timing phases.

~~~sh
python3 -B -S "$D/fixed.py" build A "$FIXED_BUILDS"
python3 -B -S "$D/fixed.py" build B "$FIXED_BUILDS"
python3 -B -S "$D/fixed.py" run "$QWEN_SNAPSHOT" "$FIXED_BUILDS" "$FIXED_RUN"
python3 -B -S "$D/fixed.py" score "$FIXED_RUN"
python3 -B -S "$D/fixed.py" verify-sources "$FIXED_RUN"
~~~

Once the fixed-KV screen passes, run ordinary streaming. Run the route witness separately from both timed phases.

~~~sh
python3 -B -S "$D/stream.py" build "$HTTP_BUILDS"
python3 -B -S "$D/stream.py" run "$QWEN_SNAPSHOT" "$HTTP_BUILDS" "$HTTP_RUN"
python3 -B -S "$D/stream.py" score "$HTTP_RUN"
~~~

Run the route witness after the timed phases.

~~~sh
python3 -B -S "$D/route.py" "$QWEN_SNAPSHOT" "$FIXED_BUILDS" "$FIXED_RUN" "$ROUTE_OUT"
~~~
