# Eight-output Q4 Gate/Up tiles on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

The Qwen2.5-0.5B-Instruct singleton driver from #112 assigns fixed lanes over the Q4 Gate and Up projections. This candidate lets each lane compute eight outputs per native call, reusing activation loads and retaining the existing FP32 arithmetic for each output. It uses the released #114 tree as the baseline. [FFN stage diagnosis](../m4-qwen-ffn-20261208/README.md) · [Frozen ordinary conditions](protocol.md)

## Results

| Fixed-KV ordinary comparison | Paired B/A median | Faster pairs | Decision |
| --- | ---: | ---: | --- |
| 1,024 tokens, one session | 1.0999 | 1/8 | Hold |
| 1,024 tokens, two sessions | 0.9515 | 3/4 | Control within bound |

Every seven-call replay matched full logits, generated IDs, the final cursor and the live FP16 KV. The one-session order medians were 1.0546 with A first and 1.1271 with B first. The two-session control uses the existing route in both arms. The ordinary HTTP stage requires a passing fixed-KV screen, so it did not run. [Ordinary journal](fixed/fixed.jsonl) · [Fixed-KV result](fixed/result.json)

A separate diagnostic switched the width inside a single instrumented process, with six mixed pairs per order, four same-mode pairs and the same KV. The 8/4 ratio was 1.0066 for the joined Gate/Up interval, with 3/12 wins. Seven-call decode had a ratio of 1.0043 with 5/12 wins. Each order's median Gate/Up ratio was above one. Same-mode pairs also varied, and the diagnostic gives no evidence of a repeatable gain from widening the tile. The released four-output route remains selected. [Same-resident journal](diagnostic/placement.jsonl) · [Diagnostic results](diagnostic/result.json) · [Decision](decision.json)

## Replay

From the repository root, replay the archives and verify the production source at the first integration revision.

~~~sh
D=validation/performance/m4-qwen-q4-octet-20261208
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
~~~

For a fresh M4 run use the pinned Go toolchain and Qwen snapshot. Use new output directories. The fixed collector builds both exact revisions and regenerates the canonical KV. The diagnostic collector reconstructs its overlay and validates the same snapshot before it starts.

~~~sh
python3 -B -S "$D/compare.py" fixed build "$BUILDS"
python3 -B -S "$D/compare.py" fixed run "$QWEN_SNAPSHOT" "$BUILDS" "$FIXED_RUN"
python3 -B -S "$D/compare.py" fixed score "$FIXED_RUN"
python3 -B -S "$D/diagnose.py" run "$QWEN_SNAPSHOT" "$FIXED_RUN/snapshots" "$DIAGNOSTIC_RUN"
python3 -B -S "$D/diagnose.py" score "$DIAGNOSTIC_RUN"
~~~
