# First-wave measurement order on Apple M4

Neither fresh original-order wave reproduced the archived whole-wave slowdown. These observations do not identify its cause.

This study revisits the first single-session Llama 3.2 3B decode wave in [PR #102](../m4-q8-head-single-20261202/README.md). A is the released pair kernel and C is the dedicated single-row, four-output Q8 vocabulary kernel. The experiment uses the original ordinary decoder binaries, Q4-mixed weights, four Go workers, FP16 KV, a 128-token prefix and seven decoder forwards per replay. [Frozen design](protocol.json) · [Executable manifests](../m4-q8-head-single-20261202/builds.json)

## Wave and slot timings

Each row is one fresh pair of resident processes. The wave figure is the median of four round ratios. Each round ratio divides total C decode time by total A decode time, including both replays of both slots for each arm. A positive change means C took longer.

| Wave | Slot order | C/A time change | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| #102 | Original | +5.52% | -6.51% | +39.48% | +17.55% | -11.74% |
| 1 | Original | -0.36% | +20.88% | -4.37% | +3.65% | -8.11% |
| 2 | Reversed | -6.50% | -7.70% | -7.01% | +19.66% | -5.99% |
| 3 | Reversed | -7.79% | -7.54% | -8.34% | -6.52% | -8.04% |
| 4 | Original | -5.33% | +14.30% | -6.77% | -5.49% | -5.17% |

One exploratory pattern appeared in round 1. C ran after A in both original waves and took 20.88% and 14.30% longer. When C ran first, it took 7.70% and 7.54% less time. The archived first round had favored C by 6.51%. This observation spans two new waves per order and does not establish the cause of the delays in archived rounds 2 and 3.

The two largest historical C delays occurred in round 2, slot 2 and round 3, slot 1. Reversing each round puts A in both positions. The table divides the two-replay sum at each of those positions by the two-replay sum at the other slot of the same implementation in that round. All labels below are one-based.

| Wave | Arm at both positions | Round 2, slot 2 / other | Round 3, slot 1 / other |
| --- | --- | ---: | ---: |
| #102 | C | 2.334 | 1.345 |
| 1 | C | 1.019 | 0.999 |
| 2 | A | 1.029 | 0.999 |
| 3 | A | 0.993 | 0.998 |
| 4 | C | 0.976 | 0.974 |

All 128 replay signatures matched #102, including output logits, KV state, token IDs and positions. The collector recorded 8 distinct PIDs. Minimum sampled free memory was 68% with 0 new swapouts. Per-slot durations, allocation counts, process exits and paired contrasts are available in the [raw journal](events.jsonl) and [scored results](results.json).

## How the positions were exchanged

Each wave launched A then C, restored the same checkpoint and warmed A then C before timing. Lowercase labels in the [collector](collect.py) use the same resident process as their uppercase counterparts. The archived B/b labels refer to C. Only the four timed slots within a round were reversed. Round chronology and the pair of consecutive replays at each slot were preserved. The four waves ran in original, reversed, reversed, original order. OS file caches and host scheduling were left under normal macOS control.

The protocol pairs waves 1–2 and 4–3. It requires the original-order wave to be slower for C and the reversed wave faster for C in both pairs. Both identified positions must also take over 5% longer than their same-arm comparison slots in each orientation. If neither original wave reproduces the slowdown, its cause remains undetermined. The 5% cutoff is descriptive. This diagnostic does not change runtime dispatch.

## Reproduction

From the repository root, replay the archived decision without a model or a Go toolchain.

~~~sh
v=validation/performance/m4-q8-head-order-20261203
python3 -B -S "$v/score.py" "$v/events.jsonl"
python3 -B -S -m unittest discover -s "$v"
~~~

For fresh M4 collection, use the Llama snapshot and ordinary A/C executables identified in the [#102 reproduction instructions](../m4-q8-head-single-20261202/README.md#reproduce). The collector checks model files, binary and source digests before timing. Use a new output directory for every collection.

~~~sh
python3 -B -S "$v/collect.py" "$LLAMA_SNAPSHOT" "$ARMS_BUILD_DIRECTORY" "$NEW_OUTPUT_DIRECTORY"
python3 -B -S "$v/score.py" "$NEW_OUTPUT_DIRECTORY/events.jsonl"
~~~
