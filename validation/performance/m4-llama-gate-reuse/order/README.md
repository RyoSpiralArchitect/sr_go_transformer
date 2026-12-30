# Does Gate/Up latency follow the range or the send position?

**The send position tracked the last finish in all four diagnostic processes.** When every 2,048-row range appeared equally often at each position, the first and third sends still accounted for 72.9% and 72.1% of last finishes with ordinary Go scheduling. Output ranges 0 and 2 accounted for 49.8% and 49.2%. Changing the order alone did not pass the ordinary decode screen.

![Last finish by send position and range](order.svg)

Every cell has 1,176 observations. Read across a row to compare different physical ranges at one send position. Read down a column to compare sending the same range earlier or later. Each cell reports the fraction of those jobs that finished last. The marginal percentages use all 4,704 layer dispatches in that process.

## What moved

We replayed the same Llama 3.2 3B Q4-mixed single-session prefix on Apple M4 with 1,024 FP16 KV tokens and four workers. Each replay generated seven forward measurements from an immutable parent. Jobs always cover the same quarter of Gate and Up. We permuted the four ranges at channel send time and recorded the actual callback range, worker ID, elapsed time and completion offset. Each layer and decode index saw all 24 permutations once per diagnostic process. Each step used each range seven times per position. See the [predeclared design](protocol.md).

| Process | Last from sends 0 + 2 | Last from ranges 0 + 2 | Replays with larger send share | Steps >100 ms |
| --- | ---: | ---: | ---: | ---: |
| Locked + CPU clocks, pass 1 | 66.07% | 50.04% | 23/24 | 41/168 |
| Locked + CPU clocks, pass 2 | 70.00% | 49.34% | 24/24 | 33/168 |
| Unlocked, pass 1 | 72.94% | 49.83% | 24/24 | 15/168 |
| Unlocked, pass 2 | 72.13% | 49.23% | 24/24 | 29/168 |

In unlocked runs, 9,407 of 9,408 latest callback starts occurred at send 0 or 2. These two positions accounted for 6,824 of 9,408 last finishes. Both unlocked passes showed the pattern below and above 100 ms. Their shares of last finishes were 72.8% and 71.8% at or below 100 ms and 74.5% and 73.5% above it. Excluding the six tied finishes left the same conclusion. Each of the 18,816 measured diagnostic dispatches used four distinct workers.

The next table shows mean microseconds per job for positions 0 and 2 minus positions 1 and 3. The start offset begins immediately before the send loop. It includes delivery, scheduling and probe overhead. Wall time covers the callback. Thread CPU is contained within that elapsed interval up to clock precision.

| Process | Start offset Δ | Callback wall Δ | Finish offset Δ | Thread CPU Δ |
| --- | ---: | ---: | ---: | ---: |
| Locked 1 | +13.86 | +29.74 | +43.61 | +31.70 |
| Locked 2 | +12.17 | +25.19 | +37.36 | +25.56 |
| Unlocked 1 | +11.52 | +16.34 | +27.86 | — |
| Unlocked 2 | +11.84 | +25.65 | +37.49 | — |

The pattern survived the change in instrumentation. This experiment does not isolate a particular Go runtime operation, core type or memory effect. Both locked and unlocked probes perturb dispatch. Individual last finishes share a process and are correlated, so the counts describe these runs.

## Ordinary decode

One common executable per mode allowed order changes between replays without reloading weights. N kept ordinary goroutine scheduling and disabled per-job probes. Its identity order uses the same experimental send loop as all variants. This compares the orders on the pinned grouped Gate/Up candidate. There is no comparison with main here.

| Send order relative to 0123 | Median step | Seven-step total | Maximum step | Maximum wins | Steps >100 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0123 identity | — | — | — | — | 9/168 |
| 1230 rotated | −0.18% | −0.36% | −1.01% | 15/24 | 16/168 |
| 0213 crossed | −0.57% | −0.22% | −2.36% | 13/24 | 11/168 |
| 3210 reversed | −0.01% | −0.02% | +0.67% | 11/24 | 12/168 |

Each percentage is the median of 24 matched time ratios expressed as a change. Negative numbers are faster. The four alternatives within a quartet ran in all 24 execution orders across two fresh processes. Controls and warmups are excluded. The crossed maximum changed by −6.65% when run before identity and +1.61% when run after it. Same-arm total ratios ranged from 0.965 to 1.112. All three alternatives increased the count above 100 ms. **Keep the current order.**

Two follow-ups changed how the four jobs ran. [Computing the fourth job on the caller](caller/README.md) reduced the join interval and increased the time until the last callback started. [Moving one tile from sends 0 and 2](tilt/README.md) narrowed the average difference between the two groups, while the spread between the first and last finishes grew in both passes. Neither approach improved ordinary decoding.

## Verification

The [initial preflight](preflight.jsonl) stopped at load before any decoding after a swap-out increase. The [recovery plan](recovery.md) checked a new 30-second preflight and 10 seconds after each load, retaining independent load and inference counters. On the full run, all power samples reported AC with low power mode off. Memory readings stayed at or above 37% free. The swap-out count remained 197,812 throughout, including all six loads. The original memory criterion also held in this run.

All 214 replays including controls and warmups matched the reference logit hashes, token IDs, positions, KV digest and size. The parent matched after every process. Race-enabled checks compared both projections bit for bit with separate computations for every permutation and swapped weights. The [compressed journal](journal.jsonl.gz) contains all rows. The [result](result.json) includes the four matrices, clock breakdowns, ties, step strata and paired controls.

The collection scripts for these three studies are preserved at `5e42761` (order), `84896d8` (caller) and `af955fa` (one tile). The source hashes in the results identify the current replay and build scripts. Following formatting and validation updates, all seven executables and their manifests rebuilt byte for byte. The compressed journals preserve the original measurements.

From the repository root, replay offline without model weights.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/order/analyze.py" | cmp - "$D/order/result.json"
python3 -B -S "$D/order/plot.py" | cmp - "$D/order/order.svg"
python3 -B -S "$D/order/caller/evaluate.py" | cmp - "$D/order/caller/result.json"
python3 -B -S "$D/order/tilt/score_shift.py" | cmp - "$D/order/tilt/result.json"
python3 -B -S -m unittest discover -s "$D"
~~~

To collect new data on M4, use the [parent setup](../README.md) through snapshot verification in a fresh private OUT. Use Go 1.27.1, the Apple command line tools, the archived model hashes and stable AC. The runner verifies manifests against the archived build and refuses mismatches. Keep the weights and snapshot private.

~~~sh
python3 -B -S "$D/order/prepare.py" "$OUT"
python3 -B -S "$D/order/panel.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/order/analyze.py" "$OUT"
~~~

## Channel delivery

The [channel comparison](channels/README.md) timed every send separately under shared and per-worker delivery. Both kept the first and third sends waiting longest. A [Go execution trace](channels/runtime/README.md) followed receivers from runnable to running.

The [wakeup study](residency/README.md) tests polling and grouped QKV. A [second comparison](residency/attention/README.md) adds attention to the per-lane job.
