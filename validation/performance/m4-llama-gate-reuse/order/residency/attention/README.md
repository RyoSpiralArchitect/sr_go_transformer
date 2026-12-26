# Llama QKV through attention in one dispatch

The [single-row follow-up](row/README.md) removes the dedicated
128 KiB page and checks a real 64-token completion. The independent
timing check remains inconclusive.

**F qualified for a [direct comparison](confirm/README.md)**. Against M it removed 49.79% of traced job wakeups. Median paired seven-forward time fell 3.95%, process CPU time fell 1.70% and the maximum step fell 3.59%. F also passed the incremental check against C.

The [earlier study](../README.md) measured fewer wakeups with QKV grouped. This [second screen](protocol.md) removes one more join per layer. It also brings back the separate Gate and Up calls in a reference arm. Each arm uses the same four blocking workers and shared queue within a replay. The model, FP16 KV parent, Q4-mixed kernels and greedy decode steps are unchanged. M reproduces the dispatch pattern of main inside the experimental binary. It does not measure a released executable.

| Arm | Gate and Up | Q, K and V | Attention | Calls per forward |
| --- | --- | --- | --- | ---: |
| M | Separate | Separate | Separate | 225 |
| A | Together | Separate | Separate | 197 |
| C | Together | Together | Separate | 141 |
| F | Together | Together | In the QKV job | 113 |

## What changes in F

Each of four jobs owns six query heads and two KV heads in one layer. It runs the same native range kernels as C, applies rotary embeddings and FP16 conversion to its own heads, then consumes just those heads in shared KV attention. Longer chains can change load balance and cache locality. The experiment measures this whole change.

Reading the new key and value before other lanes finish must preserve atomic range rejection. The [staged implementation](lane.go.txt) reuses one 128 KiB scratch page across layers, copies the earlier rows of the current page and stages disjoint head ranges of the new row there. The other pages remain shared. After all four jobs join, the owner checks the earliest invalid element and publishes the new row only on success. The change is confined to this exact Llama shape in the disposable build. Scratch is reported separately from the float workspace. Once allocated it stays resident for the rest of the target cell. Bypass controls use a fresh workspace.

The [race test](checks.go.txt) compares every output bit and KV page across 12 positions in two layers. It forces an FP16 overflow in the last lane, checks the error against the normal store, verifies that no page changed and retries successfully.

## Target

One 1,024-token session on Apple M4 with four workers and Go 1.27.1. All 24 arm permutations occur once across two fresh processes. Positive numbers mean more time. The table uses median paired changes and wins in the sum of seven forwards. Both order columns refer to that sum. Process CPU time is user plus system. T has one owner-side count per dispatch, no job timestamps and no execution trace during timing.

| Pair | Median step | Seven forwards | Wins | Pass 1 / 2 | Numerator earlier / later | Max step | CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C/A | −1.82% | −1.48% | 17 | −2.23 / −1.08% | −1.48 / −1.92% | −1.58% | −0.34% |
| F/C | −1.47% | −1.42% | 18 | −1.14 / −2.33% | −0.98 / −3.63% | −2.89% | −1.17% |
| A/M | −0.44% | −0.62% | 13 | +0.12 / −1.28% | −1.18 / −0.11% | +0.47% | +0.01% |
| C/M | −1.60% | −0.62% | 15 | +0.43 / −1.21% | −0.56 / −2.06% | −0.61% | −0.02% |
| F/M | −3.85% | −3.95% | 18 | −3.19 / −4.38% | −4.18 / −3.86% | −3.59% | −1.70% |
| F/A | −2.87% | −4.05% | 20 | −7.75 / −2.23% | −3.43 / −6.75% | −6.07% | −1.19% |

| Arm | Forwards/s | Pass 1 / 2 | >100 ms of 168 | Worst, ms | User / system CPU, s | CPU / wall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M | 7.47 | 6.74 / 8.38 | 150 | 255.50 | 70.633 / 1.466 | 3.20 |
| A | 7.24 | 6.25 / 8.61 | 151 | 360.93 | 71.653 / 1.526 | 3.15 |
| C | 7.56 | 6.68 / 8.71 | 145 | 250.77 | 70.317 / 1.177 | 3.22 |
| F | 7.87 | 6.94 / 9.08 | 144 | 223.75 | 68.724 / 1.076 | 3.27 |

Throughput is aggregate forwards divided by aggregate time. The median of paired ratios measures a different quantity. For every arm all 84 mixed steps in pass one exceeded 100 ms. That count had no room to distinguish variants until pass two. The eight same-arm repeats ranged from −7.37% to +12.43%. Small differences and absolute rates on this host should be interpreted cautiously.

## Independent trace

Two traced replays per arm cover 14 target forwards after one warmup replay. Delays run from runnable to running. F reduced wakeups by a further 19.87% compared with C. Individual remaining wakeups still took several microseconds.

| Arm | Jobs / forward | Wakes in pass 1 / 2 | Wakes / forward | Change vs M | Median / p95 delay, µs |
| --- | ---: | ---: | ---: | ---: | ---: |
| M | 900 | 6,300 / 6,300 | 900.00 | — | 6.27 / 22.66 |
| A | 788 | 5,516 / 5,516 | 788.00 | −12.44% | 7.30 / 22.46 |
| C | 564 | 3,947 / 3,948 | 563.93 | −37.34% | 7.94 / 24.19 |
| F | 452 | 3,163 / 3,163 | 451.86 | −49.79% | 8.00 / 24.77 |

A separate sender-side check matched 56,780 job wakeups including warmups. Another 48 wakes were shutdowns. The trace gives no timing input to the speed comparison.

## Bypass controls and audit

At 128 tokens with a single session and 1,024 tokens with two sessions, every arm issued 225 dispatches on all seven steps. No scratch page was allocated. Relative to M, the paired median elapsed changes for A, C and F were −0.38%, −0.27% and −0.19% for short prompts, and −0.40%, −5.93% and −1.85% for two sessions. These paths ran the same work. Use them to gauge variation and check for regressions.

All 200 untraced and 12 traced replays matched the pinned logit hashes, generated IDs, positions, KV digest and size. The immutable parent matched after every cell. Each target workspace retained 652,400 bytes in float buffers, plus 131,072 bytes after the first F replay in that cell. Minimum free memory was 36% during comparison and 41% during tracing. AC held with no additional swap-outs. The binary and manifest were reproduced byte for byte.

See the [score](result.json), [timing journal](journal.jsonl.gz), [wakeups](trace/wakeups.jsonl.gz) and [reproduction instructions](../reproduce.md).
