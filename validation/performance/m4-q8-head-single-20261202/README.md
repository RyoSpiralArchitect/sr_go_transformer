# Single-row Q8 vocabulary projection on Apple M4

The released pair kernel remains the default for one row. The dedicated four-output kernel cut median paired projection time by 36.35% and single-session decoder time by 6.96% on Llama 3.2 3B. The first decoder wave took 5.52% longer, missing the requirement for an improvement in every wave. [Decision](decision.json)

## Kernels and acquisition

The Q4-mixed Llama 3.2 3B decoder uses its tied Q8 embedding matrix to compute 128,256 vocabulary logits from a 3,072-element normalized activation. A fixed pool of four Go workers parallelized the output channels. Head weights use signed bytes with one FP32 scale per 64 values. From the same 128-token prefix and FP16 KV cache, the decoder supplied seven distinct activation vectors for replay on Go 1.27.1, darwin/arm64. [Protocol and source revisions](protocol.json)

| Arm | Single-row computation | Native calls per projection |
| --- | --- | ---: |
| A | Released #101 pair kernel, including its second-input check | 64,128 |
| B | Dedicated one-row kernel, two outputs per call | 64,128 |
| C | Dedicated one-row kernel, four outputs per call | 32,064 |

A versus B measures the whole one-row specialization. B takes one activation slice, contiguous weight and scale slices and a destination pointer. This changes argument passing, slice checks, result stores and reduction work alongside removal of the inner second-input branch. B versus C compares output tiling under the dedicated calling convention. C reuses each activation load across four vocabulary channels and halves the number of calls. The per-output accumulation and block-scale rounding order is preserved.

Separate instrumented decoder runs checked the native call sites for all three arms. On two-session Llama, each retained the released four-output kernel at 32,064 calls per forward. Both session counts reproduced the seven input digests, complete logit digests and decode signatures of #101. These checks cover the measured inputs. [A witness](reference.json) · [B witness](ablation.json) · [C witness](routing.json)

## Captured projection

Each fresh process replayed the same resident weights and seven activations. For each timed sweep, the harness bound the requested native dispatcher before running all seven projections through the usual head entry point. Model loading, prefix preparation and transformer-block forwards were outside the projection timer. Separate untimed calls checked kernel selection, and every timed result was hashed after timing. Input, weight and scale hashes were checked again at the end. The second process reversed both the pair sequence and slot order. The table reports candidate time divided by reference time within each pair. [Events](events.jsonl) · [Scores](results.json)

| Comparison | Median ratio | Time change | Faster pairs | Process medians | Reference first / candidate first | Failed criteria |
| --- | ---: | ---: | ---: | --- | --- | --- |
| B/A | 0.9929 | -0.71% | 7/12 | 0.9979, 0.9929 | 0.9856, 1.0085 | wins, both orders, exceeds same kernel variation |
| C/A | 0.6365 | -36.35% | 12/12 | 0.6193, 0.6396 | 0.6548, 0.6266 | none |
| C/B | 0.6451 | -35.49% | 12/12 | 0.6504, 0.6442 | 0.6561, 0.6437 | none |

| Comparison | Median seven-projection sweep, ms (reference / candidate) | Allocations | Allocated bytes |
| --- | ---: | ---: | ---: |
| B/A | 101.51 / 101.10 | 7 / 7 | 896 / 896 |
| C/A | 101.47 / 64.27 | 7 / 7 | 896 / 896 |
| C/B | 100.18 / 64.31 | 7 / 7 | 896 / 896 |

The dedicated two-output change alone missed qualification. Four-output tiling qualified against both two-output kernels, so only C advanced to whole-decoder timing.

The four same-mode pairs per arm gave second/first median ratios of 1.0108, 0.9953, 1.0222 for A, B and C, respectively. The pooled median absolute change across these 12 pairs was 1.56%. All 672 measured single-row projections reproduced the reference logit bits. Minimum sampled free memory was 69%, with 0 new swapouts.

Each comparison required a median ratio ≤0.995, at least nine wins in 12 pairs, a median below one in both processes and both orders, and an improvement exceeding the pooled same-mode variation. B/A and C/A also required median allocations and bytes at or below A. The protocol selects C if C/A passes and either C/B passes or B/A fails. Otherwise it selects B when B/A passes, or retains A. [Selection rule](protocol.json)

## Ordinary decoder

The ordinary runner compared A with C. Its journal labels the second executable B, mapped to arm C by its pinned executable digest. Automatic dispatch was active in both executables. Each timed replay covered seven complete decoder forwards per session from a prepared prefix. Model loading, prefix prefill, token selection and logit hashing were outside the decode timer. [Acquisition order](ordinary/collection.jsonl) · [Scores](decision.json)

Across both single-session Llama blocks the aggregate throughput was **12.92 → 13.85 tok/s**. The median within-round duration ratio was 0.9304 (-6.96%), with 14/16 wins and 11/16 fully separated rounds. In a fully separated round, both candidate durations are shorter than both reference durations. The four wave medians were 1.0552, 0.9225, 0.9364, 0.9289. Throughput is the median of each arm’s per-round token rates, aggregated across active sessions. The time ratio is the median of the within-round candidate/reference duration ratios.

| Block | Sessions | Aggregate tok/s (A / C) | Median paired ratio | Wave medians | Wins | Median allocations (A / C) | Median bytes (A / C) | Failed allocation, memory or control checks |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 1 | 11.96 / 13.09 | 0.9294 | 1.0552, 0.9225 | 6/8 | 14 / 14 | 29568 / 29568 | none |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 2 | 20.53 / 20.54 | 0.9987 | 0.9899, 0.9993 | 4/8 | 14 / 14 | 29568 / 29568 | none |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 1 | 57.79 / 57.72 | 1.0009 | 0.9968, 1.0030 | 4/8 | 14 / 14 | 29568 / 29568 | none |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 2 | 85.44 / 85.49 | 1.0004 | 0.9999, 1.0005 | 4/8 | 14 / 14 | 29568 / 29568 | none |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 1 | 13.06 / 14.13 | 0.9304 | 0.9364, 0.9289 | 8/8 | 14 / 14 | 29568 / 29568 | none |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 2 | 20.81 / 20.80 | 0.9972 | 0.9946, 0.9991 | 5/8 | 14 / 14 | 29568 / 29568 | none |
| [GPT-2](ordinary/gpt2.jsonl) | 1 | 165.93 / 166.10 | 0.9995 | 0.9992, 0.9998 | 6/8 | 14 / 14 | 29568 / 29568 | none |
| [GPT-2](ordinary/gpt2.jsonl) | 2 | 260.84 / 261.17 | 0.9987 | 0.9979, 1.0006 | 5/8 | 14 / 14 | 29568 / 29568 | none |

For the target, median absolute variation between repeated runs of the same executable was 0.86% for A and 1.46% for C. The pooled target required a ratio ≤0.995, ≥13/16 wins, ≥8/16 fully separated rounds and a ratio <1 in each wave. Each two-session Llama block and each Qwen and GPT-2 session count required a paired median ≤1.03 and both wave medians ≤1.05. All cases required equal median allocation counts and bytes, at least 30% sampled free memory and zero new swapouts. All 512 replays matched their reference signatures. The minimum free-memory observation across blocks was 51%, and the maximum swapout increase within a block was 0.

The first single-session Llama wave was the only missed ordinary criterion. Its time ratio was 1.0552 against a strict upper bound of 1. The remaining target, control, allocation and memory checks passed.

## Reproduce

Run the following from the repository root to verify the archived routing, projection timings, decoder decision and validation tests.

~~~sh
v=validation/performance/m4-q8-head-single-20261202
python3 -B -S "$v/reference.py" verify
python3 -B -S "$v/capture.py" score "$v/events.jsonl"
python3 -B -S "$v/head.py" decision "$v/ordinary" --screen "$v/events.jsonl"
python3 -B -S -m unittest discover -s "$v"
~~~

Pass the merge commit to the release checker to verify its production source files against the shipping decision. Run `python3 -B -S "$v/verify_release.py" <release-commit>`.

For fresh measurements, use Go 1.27.1 on an Apple M4 and a full checkout with the three source revisions in the protocol. Set LLAMA_SNAPSHOT to the local Llama 3.2 3B snapshot matching the journal file digests. QWEN_SNAPSHOT and GPT2_SNAPSHOT identify the matching Qwen2.5 0.5B and GPT-2 snapshots for the ordinary comparison. [Build and source pins](pins.json)

~~~sh
set -eu
v=validation/performance/m4-q8-head-single-20261202
out=$(mktemp -d)
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/fixture"
fixture="$out/fixture/B"
python3 -B -S "$v/head.py" build "$fixture" "$out/arms"
python3 -B -S "$v/capture.py" build "$fixture" "$out/capture"
cmp "$v/builds.json" "$out/arms/builds.json"
cmp "$v/build.json" "$out/capture/build.json"

for arm in A B C; do
  case "$arm" in A) name=reference ;; B) name=ablation ;; C) name=routing ;; esac
  python3 -B -S "$v/reference.py" build "$arm" "$fixture" "$out/$arm"
  cmp "$v/$name.build.json" "$out/$arm/manifest.json"
  python3 -B -S "$v/reference.py" run "$arm" "$LLAMA_SNAPSHOT" "$out/$arm" "$out/$arm-observed"
  cmp "$v/$name.json" "$out/$arm-observed/observation.json"
done

python3 -B -S "$v/capture.py" run "$LLAMA_SNAPSHOT" "$out/capture" "$out/screen"
events="$out/screen/events.jsonl"
python3 -B -S "$v/capture.py" score "$events" > "$out/screen-result.json"
if python3 -B -S -c 'import json,sys; sys.exit(not json.load(open(sys.argv[1]))["passed"])' "$out/screen-result.json"; then
  python3 -B -S "$v/head.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/arms" "$out/ordinary" --screen "$events"
fi
python3 -B -S "$v/head.py" decision "$out/ordinary" --screen "$events"
~~~
