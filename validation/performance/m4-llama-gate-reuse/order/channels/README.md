# Does one channel per worker reduce the Gate/Up start delay?

**Keep the single shared queue.** For both the shared and fully private routes, the first or third send waited longest in 4,703 of 4,704 dispatches. Using private channels throughout changed ordinary seven-step time by −0.05% and the paired maximum by −0.54%. Both changes reversed between passes.

The [Go execution trace](runtime/README.md) provides a second observation. In all 1,568 measured dispatches the fourth receiver resumed on the same Go scheduling resource (P) that made it runnable. The first three receivers usually began on Ps that had just left the idle state. This pattern persisted with private channels.

## Design

We used Go 1.27.1 on Apple M4 with four workers, one Llama 3.2 3B Q4-mixed session and a fixed 1,024-token FP16 KV parent. Each replay ran the same seven greedy forwards over all 28 layers. Each dispatch sent four jobs in succession and waited for four completions on a shared channel. Each job computed 64 tiles of 32 rows in **each** of Gate and Up. There was no stealing or overlap between ranges.

| Arm | How each worker receives jobs | Gate/Up jobs | Other parallel jobs |
| --- | --- | --- | --- |
| Q | One input | Shared | Shared |
| S | Select between two inputs | Shared | Shared |
| D | Select between two inputs | Per worker | Shared |
| P | One input | Per worker | Per worker |

Q and P use one queue of capacity four or four queues of capacity one respectively. S and D keep both sets of queues and use the same receive loop. D/S isolates the Gate/Up destination under that loop. D/Q includes the extra receive choice. P/Q compares the two single-input topologies over the whole executor. Here the letter P labels an arm. The runtime note uses Go P for a scheduler resource.

The [protocol](protocol.md) fixes the grouped projection [candidate](../../candidate.txt), controls and screen. The trial harness selects destinations outside timing, starts a fresh four-worker pool for each replay and reuses it across the seven forwards. It changes no arithmetic. The Q control uses the same lookup as the other arms. This study compares variants of the experimental dispatcher. It does not measure a gain over main.

## Send to callback entry

G recorded time immediately before and after each individual send, at callback entry and exit, and after the fourth join. The first four columns below show median / nearest-rank p95 in µs from immediately before that send to callback entry. The final column shows the median of the longest of the four lags within each dispatch. Positions are one-based.

| Route | Send 1 | Send 2 | Send 3 | Send 4 | Longest lag |
| --- | ---: | ---: | ---: | ---: | ---: |
| Q | 13.334 / 18.250 | 5.750 / 6.500 | 12.458 / 17.334 | 0.167 / 0.250 | 16.500 |
| S | 13.625 / 18.417 | 5.792 / 6.583 | 12.625 / 17.625 | 0.208 / 0.292 | 16.583 |
| D | 13.583 / 18.333 | 5.791 / 6.583 | 12.458 / 17.459 | 0.250 / 0.292 | 16.542 |
| P | 13.792 / 18.208 | 5.750 / 6.542 | 12.542 / 17.375 | 0.208 / 0.250 | 16.542 |

Each row covers 4,704 measured dispatches. Physical ranges covered every permutation at each layer and forward. For D and P, mapping the first send to each worker equally often put every worker in each position 1,176 times. T used identity order and mapping. We observed four distinct workers per measured G dispatch. No measured callback began before the matching send returned. The first send itself took 0.54–0.58 µs at the median. Other sends took about 0.08 µs.

| Route | Longest lag on 1 or 3 | Started 4 → 2 first | Last finish on 1 or 3 | Median lag difference, µs |
| --- | ---: | ---: | ---: | ---: |
| Q | 4,703 | 4,688 | 3,642 | +11.17 |
| S | 4,704 | 4,687 | 3,619 | +11.19 |
| D | 4,704 | 4,683 | 3,618 | +11.17 |
| P | 4,703 | 4,689 | 3,650 | +11.19 |

The difference is the mean of lags 1 and 3 minus that of 2 and 4 within each dispatch. Its median stayed positive in each process for each route. Five longest lags tied across all routes. Breaking ties by earliest send or excluding them gives the same conclusion. The most delayed job need not finish last. For a descriptive check of the starting order we sorted callback entry times, which gave 4 → 2 first in 18,747 of 18,816 dispatches.

Across 24 matched groups, P/Q increased the sum of per-dispatch longest lags by 0.56% and reduced the summed Gate/Up interval through join by 1.00% (17/24 faster). D/S changed the same measures by +0.19% and +0.08%. G collects extra timestamps and varies the mappings. Only T measures ordinary decoder speed.

## Ordinary decode

T contains no job timestamps or worker probes. G1, T1, T2 and G2 used fresh resident processes. Within a mode the same executable ran all four routes, with each of 24 execution orders used once across both passes. Each ordinary arm contributed 24 replays and 168 forwards. Warmups and adjacent repeats of the same arm are excluded from estimates.

| Paired time change | Median step | Seven-step total | Maximum step | Faster maxima |
| --- | ---: | ---: | ---: | ---: |
| D / S · change only Gate/Up routing | +0.02% | +0.35% | +2.18% | 10/24 |
| S / Q · listen on both inputs | −0.01% | +0.25% | +0.41% | 11/24 |
| D / Q · private Gate/Up including select | −0.01% | +0.31% | +0.59% | 12/24 |
| P / Q · private throughout | −0.06% | −0.05% | −0.54% | 14/24 |

Each change is the median of 24 within-quartet ratios. Negative values mean less elapsed time. The table below reports absolute summaries separately. Throughput divides all 168 forwards by the sum of their measured times, so it is sensitive to slow steps.

| Arm | Median of step medians | Median seven-step total | Worst single step | Steps >100 ms, pass 1 + 2 | Forwards/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Q | 79.13 ms | 559.39 ms | 144.60 ms | 7 + 8 | 11.99 |
| S | 79.48 ms | 561.14 ms | 103.98 ms | 1 + 1 | 12.39 |
| D | 79.14 ms | 560.63 ms | 111.76 ms | 2 + 10 | 12.15 |
| P | 79.13 ms | 555.41 ms | 116.03 ms | 0 + 19 | 12.04 |

The P/Q total changed by −0.40% in T1 and +0.07% in T2. Maximum changes were −1.07% and +0.25%. S had the fewest steps above 100 ms, although its paired median maximum increased and changed direction across passes. S was a receive-loop control. Treat its exceedance count as exploratory. Same-arm total changes spanned −2.56% to +4.74%. Neither private route met the criteria for independent confirmation. The allocation counters for each measured ordinary replay reported 11 allocations and 3,671,488 bytes across seven timed forwards. Executor setup falls outside these counters.

## Evidence and reproduction

An [initial attempt](preflight.jsonl) stopped after loading, before any decode. We kept that record and [required stable headroom](restart.md) before starting over. In the complete run all power readings showed AC with low power off, free memory was at least 36% and swap-outs held at 319,540 through all loads and replays. All 240 replays matched the pinned logit digests, generated IDs, positions, KV digest and size, including warmups and controls. The parent snapshot matched at exit. Both staged executables passed race and bitwise projection checks over all 24 permutations with swapped weights. Independent rebuilds matched the binary and manifest bytes.

Replay the [journal](journal.jsonl.gz), [score](result.json) and [runtime event projection](runtime/README.md) without a model from the repository root.

~~~sh
D=validation/performance/m4-llama-gate-reuse/order/channels
python3 -B -S "$D/score_channels.py" | cmp - "$D/result.json"
python3 -B -S "$D/runtime/score_trace.py" | cmp - "$D/runtime/result.json"
python3 -B -S -m unittest discover -s "$D/../.."
~~~

For a new M4 run, follow the [parent setup](../../README.md) through snapshot verification in a fresh private OUT. Use a full checkout containing the pinned revisions. A new measurement needs stable AC. Each collection folder is single-use. The G and T names also occur in other experiments, so give each study its own folder.

~~~sh
set -e
python3 -B -S "$D/build_channels.py" "$OUT"
python3 -B -S "$D/settle.py" "$OUT"
python3 -B -S "$D/notify.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/score_channels.py" "$OUT"
~~~

The [next experiment](../residency/README.md) keeps the shared channel and tests how often a worker has to wake up between kernels.
