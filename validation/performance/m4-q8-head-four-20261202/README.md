# Four-output Q8 vocabulary projection on Apple M4

The four-output NEON tile passed both the projection and decoder comparisons. Darwin arm64 now uses it for a native Q8 vocabulary head with two input rows, four workers, 128,256 output channels and 3,072 weights per channel. [Decision](decision.json) · [Frozen protocol](protocol.json)

Llama 3.2 3B uses a tied Q8 vocabulary head under Q4-mixed. In a profile of release #99, this kernel accounted for 1.12 of 10.60 sampled CPU seconds (10.6%) over four two-session replays. This experiment uses release #100 as its baseline. Its ordinary executable matched the archived #100 binary and source hashes. [Earlier CPU profile](../m4-compact-attention-20261202/profile.json) · [Ordinary build manifests](builds.json)

Both kernels reuse each converted Q8 weight across two input rows. Computing four adjacent logits per call lets the candidate reuse each pair of FP32 input vectors across four outputs. Both traverse all 394,002,432 signed byte weights and use one FP32 scale per 64 weights. The candidate preserves the order of fused multiply-adds and the per-block reduction before applying each scale. [Candidate implementation](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/42300d9255409fab8b996120c72a4313019f4d8d)

## Observed head calls

A release and a candidate witness each replayed seven forwards from 128-token prefixes with four workers and FP16 KV. The following counts are per forward. The SHA-256 digests of the ordered FP32 input rows and all output logits matched at every step, together with the final KV and generated token IDs. [Release observations](reference.json) · [Candidate observations](routing.json)

| Active sessions | Release calls | Candidate calls | Logits per forward |
| ---: | --- | --- | ---: |
| 1 | 64,128 × two outputs | 64,128 × two outputs | 128,256 |
| 2 | 64,128 × two outputs | 32,064 × four outputs | 256,512 |

## Captured projection

Each of two fresh processes retained the model's Q8 head and captured the final normalized hidden states for the same seven decode steps. A sweep projected all seven pairs through the same four-worker Go executor. Within each process the two kernels ran in alternating orders, alongside same-kernel pairs. The timer covered the projections. Input capture, tile counts and output hashes were collected outside the timer. The weight bytes and block scales had the same hashes in both processes, including after the last sweep. [Capture executable](build.json) · [All events and timings](events.jsonl)

| Timed sweep of seven head projections | Two outputs | Four outputs |
| --- | ---: | ---: |
| Median duration across mixed pairs | 103.57 ms | 76.60 ms |
| Median allocations | 7 | 7 |
| Median allocated bytes | 896 | 896 |

Across 24 mixed pairs, the median four-output/two-output time ratio was **0.7447** (-25.53%), with 23/24 four-output wins. The two process medians were 0.7447, 0.7428. With the two-output tile first, the median was 0.7476. With the four-output tile first, it was 0.7228. The eight same-kernel controls had a median absolute time change of 5.95%. Mixed-pair ratios ranged from 0.6849 to 1.0982. All 448 measured two-row projections reproduced the release's full output bits. Minimum sampled free memory was 59%, with 0 new swapouts. [Projection results](results.json)

Qualification requires at least 18/24 four-output wins, a pooled median ratio of at most 0.995, and a median below one in each process and each order. The observed improvement must exceed the same-kernel median absolute variation. Median allocations and allocated bytes must stay at or below the release values. [Comparison schedule](../m4-down-four-outputs-20261202/protocol.json)

## Ordinary decoder

Each source-pinned executable used automatic dispatch. Each timed replay covered seven complete decoder forwards from a 128-token prefix per session with FP16 KV. Prefix preparation and output verification were outside the timer. Two-session Llama throughput was **16.59 → 16.87 aggregate tok/s**. The median paired duration changed by -3.28%, with 13/16 faster rounds and 9/16 fully separated rounds. In a fully separated round both candidate observations are shorter than both release observations. The target wave medians were 0.9836, 0.9606, 0.9533, 0.9729. [Acquisition order](ordinary/collection.jsonl) · [All scores](decision.json)

| Model and block | Sessions | Release tok/s | Candidate tok/s | Median paired time B/A | Wave ratios | Wins |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 1 | 11.23 | 11.03 | 1.0007 | 1.0479, 0.9840 | 4/8 |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 2 | 17.19 | 17.66 | 0.9731 | 0.9836, 0.9606 | 7/8 |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 1 | 52.67 | 53.05 | 1.0004 | 0.9898, 1.0052 | 4/8 |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 2 | 75.48 | 75.31 | 0.9989 | 0.9960, 1.0048 | 4/8 |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 1 | 10.70 | 10.62 | 1.0092 | 1.0210, 0.9941 | 3/8 |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 2 | 15.72 | 16.43 | 0.9642 | 0.9533, 0.9729 | 6/8 |
| [GPT-2](ordinary/gpt2.jsonl) | 1 | 159.15 | 159.11 | 0.9982 | 0.9982, 0.9987 | 5/8 |
| [GPT-2](ordinary/gpt2.jsonl) | 2 | 251.72 | 252.62 | 0.9986 | 1.0013, 0.9805 | 4/8 |

The target requires a paired median at most 0.995, at least 13 wins and 8 fully separated rounds, and four wave medians below one. For the single-session and other-model controls the limits are 1.03 for the pooled median and 1.05 for each wave. All control and memory checks passed. On the two-session target, median absolute time changes within a repeated executable were 1.35% on the release and 2.11% on the candidate. All 512 replays matched the reference signatures. Minimum sampled free memory was 41%, with 0 new swapouts. [Ordinary comparison rules](../m4-q4-down-20261202/protocol.json)

## Reproduce

From the repository root, Python 3 can verify the two archived routing witnesses, recompute the result and replay the corruption tests.

```sh
v=validation/performance/m4-q8-head-four-20261202
python3 -B -S "$v/reference.py" verify
python3 -B -S "$v/capture.py" score "$v/events.jsonl"
python3 -B -S "$v/head.py" decision "$v/ordinary" --screen "$v/events.jsonl"
python3 -B -S -m unittest discover -s "$v"
```

For fresh collection, use Go 1.27.1 on a native Apple M4 and a full checkout containing the commits in the protocol. Set `LLAMA_SNAPSHOT` to the local Llama snapshot matching the file digests in the capture journal. The pinned manifests identify the compiler outputs, collector sources and model observations. [Archive pins](pins.json)

```sh
set -eu
v=validation/performance/m4-q8-head-four-20261202
out=$(mktemp -d)
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/fixture"
fixture="$out/fixture/B"
python3 -B -S "$v/head.py" build "$fixture" "$out/arms"
python3 -B -S "$v/capture.py" build "$fixture" "$out/capture"
cmp "$v/builds.json" "$out/arms/builds.json"
cmp "$v/build.json" "$out/capture/build.json"

for arm in release candidate; do
  if [ "$arm" = release ]; then name=reference; else name=routing; fi
  python3 -B -S "$v/reference.py" build "$arm" "$fixture" "$out/$arm"
  cmp "$v/$name-build.json" "$out/$arm/manifest.json"
  python3 -B -S "$v/reference.py" run "$LLAMA_SNAPSHOT" "$out/$arm" "$out/$arm-observed"
  cmp "$v/$name.json" "$out/$arm-observed/observation.json"
done

python3 -B -S "$v/capture.py" run "$LLAMA_SNAPSHOT" "$out/capture" "$out/screen"
events="$out/screen/events.jsonl"
python3 -B -S "$v/capture.py" score "$events" > "$out/screen-result.json"
if python3 -c 'import json,sys; sys.exit(not json.load(open(sys.argv[1]))["passed"])' "$out/screen-result.json"; then
  python3 -B -S "$v/head.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/arms" "$out/ordinary" --screen "$events"
fi
python3 -B -S "$v/head.py" decision "$out/ordinary" --screen "$events"
```

A passing projection result opens the four ordinary blocks. Set `QWEN_SNAPSHOT` and `GPT2_SNAPSHOT` to the local Qwen2.5 0.5B and GPT-2 snapshots for that comparison.
