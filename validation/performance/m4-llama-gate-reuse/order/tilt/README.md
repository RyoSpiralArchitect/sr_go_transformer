# A fixed one-tile shift on Apple M4

**Keep the equal split.** Moving 32 output rows per matrix from send 0 to 1 and from 2 to 3 brought the two groups' average finish times closer together. It also moved the most frequent last finish to send 1. The time between the first and last finishes grew in both diagnostic processes. The ordinary decoder took longer in both passes.

This [follow-up](protocol.md) used the same Llama 3.2 3B Q4-mixed snapshot, 1,024 FP16 KV tokens, one session and four workers as the [permutation study](../README.md). Each arm queued all four jobs in order 0123. A tile covers 32 contiguous rows of both Gate and Up. We varied only the two interior boundaries after sends 0 and 2, using a single executable per measurement mode.

## Ordinary decode

We compared the split S with equal B and opposite R in 24 matched triplets. Each of the six execution orders appeared twice per process. Each replay measured seven sequential greedy forwards with no job clocks. The changes are medians of paired time ratios. Positive values mean S took longer.

| S compared with | Median step | Seven-step total | Maximum step | S faster on maximum |
| --- | ---: | ---: | ---: | ---: |
| B, equal | +2.18% | +6.51% | +16.80% | 6/24 |
| R, opposite | +0.14% | +1.43% | +2.14% | 12/24 |

| Arm | Tiles by send | Steps above 100 ms | Median of replay maxima | Largest single step |
| --- | --- | ---: | ---: | ---: |
| B | 64, 64, 64, 64 | 22/168 | 92.88 ms | 213.05 ms |
| S | 63, 65, 63, 65 | 55/168 | 109.89 ms | 200.31 ms |
| R | 65, 63, 65, 63 | 50/168 | 105.55 ms | 182.92 ms |

The largest individual step happened in B. Across matched replays the median S/B maximum increased by 23.27% in pass one and 5.70% in pass two. The corresponding seven-step increases were 8.23% and 2.66%. Same-arm total ratios ranged from 0.823 to 1.047. Neither comparison passed the screen. Warmups and same-arm controls are excluded from the estimates.

## Where the last finish moved

The unlocked diagnostic validated the actual tile counts on every callback. There were 4,704 measured layer dispatches per arm. The signed difference is the mean finish offset of sends 0 and 2 minus that of sends 1 and 3. In each dispatch the spread is the latest finish minus the earliest. The median difference and spread are follow-up descriptions of the traces.

| Arm | Last from 0 or 2 | Mean difference | Median difference | Median spread |
| --- | ---: | ---: | ---: | ---: |
| B | 73.47% | +27.37 µs | +9.75 µs | 54.98 µs |
| S | 30.87% | +2.55 µs | −17.17 µs | 57.46 µs |
| R | 80.59% | +68.19 µs | +36.31 µs | 81.17 µs |

For S, send 1 alone finished last in 2,483 of 4,704 calls. The small mean difference combines +16.65 µs and −11.56 µs across the two processes. The median spread rose from 82.58 to 88.08 µs in the first process and from 23.81 to 31.44 µs in the second. The earliest tied send wins ties, which occurred in four B, one S and three R calls.

Across seven forwards, the sum of Gate/Up dispatch intervals through the join changed by +0.50% against B (10/24 faster) and −2.51% against R (19/24 faster). This diagnostic used separate processes and extra clocks. Its intervals cannot explain the entire ordinary decode change.

## Guard checks and replay

All 180 replays including controls and warmups matched the reference logit hashes, IDs, positions, KV digest and size. The parent snapshot stayed intact. The host was on AC with low power mode off and at least 35% free memory. The swap-out counter rose by 6,512 during the second ordinary model load, from 197,812 to 204,324. It held steady for the required ten seconds before warmup and throughout all four processes after loading. Both ordinary passes are included under the [load rule](../recovery.md).

Replay the [journal](journal.jsonl.gz) against the [saved score](result.json) without the model.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/order/tilt/score_shift.py" | cmp - "$D/order/tilt/result.json"
~~~

To collect new data follow the [parent setup](../../README.md) through snapshot verification on M4. Use a fresh private OUT because the caller and shift builds use the same executable names. The build compares both projections with separate Gate and Up computations under the race detector for all 24 permutations and all three splits.

~~~sh
python3 -B -S "$D/order/tilt/build_shift.py" "$OUT"
python3 -B -S "$D/order/tilt/shift.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/order/tilt/score_shift.py" "$OUT"
~~~
