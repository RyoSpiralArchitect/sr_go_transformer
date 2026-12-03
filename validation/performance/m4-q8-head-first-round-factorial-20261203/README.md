# First-round warmup and timing order on Apple M4

Neither order consistently penalized the four-output kernel under the prespecified 5% rule. It took longer than the released kernel in two of the eight fresh process pairs. Both losses occurred after warming the four-output kernel first. Each of those two conditions favored it in the other pass.

In [the previous experiment](../m4-q8-head-order-20261203/README.md), the four-output kernel ran slower in the first round when timed second on both occasions. Warmup order was fixed. Here both orders vary independently. A is the released two-output kernel and C is the single-row, four-output candidate. Both are the same ordinary executables used in the preceding M4 study. [Build manifests](../m4-q8-head-single-20261202/builds.json) · [Frozen design](protocol.json)

## Cell timings

Each cell used two fresh resident processes on one M4. A loaded before C. The warmup column gives the order of the two prepare requests, one per arm. The timed column gives the order of the two arms in the first round. The second pass visited the four conditions in reverse chronological order. Each arm performed four timed replays of seven decoder forwards, using Llama 3.2 3B with Q4-mixed weights, FP16 KV, a 128-token prefix, one session and four workers. File caches remained under normal macOS management.

The table shows total decoder seconds for all 28 forwards per arm. A positive time change means C took longer than A in that condition. Preparation, model loading and request overhead fall outside the forward timers.

| Warmup | Timed | Pass 1 seconds A / C | Change C vs A | Pass 2 seconds A / C | Change C vs A |
| --- | --- | ---: | ---: | ---: | ---: |
| A → C | A → C | 2.035 / 1.856 | -8.77% | 2.068 / 2.030 | -1.84% |
| A → C | C → A | 2.169 / 2.112 | -2.64% | 2.185 / 1.892 | -13.39% |
| C → A | A → C | 2.018 / 2.067 | +2.39% | 2.024 / 1.895 | -6.35% |
| C → A | C → A | 2.067 / 1.998 | -3.34% | 2.073 / 2.329 | +12.38% |

In the largest loss (12.38%), C's four successive replays took 663, 608, 550 and 508 ms. A's took 514, 524, 517 and 517 ms. In the smaller loss (2.39%), C's slowest replay was its third. A fixed penalty on C's first timed replay would not explain both observations.

## Order effects

Each entry measures how much the C/A time ratio changed when C went from first to second on the varied axis. The other order is held fixed within the same pass. A positive value means going second disadvantaged C relative to A. The rule requires all four ratios for an axis to exceed 1.05, or all four to fall below its reciprocal. The cutoff is a practical effect size.

| Varied order | Fixed order on the other axis | Pass 1 | Pass 2 |
| --- | --- | ---: | ---: |
| Warmup | A → C | -10.90% | +4.82% |
| Warmup | C → A | +0.73% | -22.93% |
| Measurement | A → C | -6.30% | +13.33% |
| Measurement | C → A | +5.93% | -16.67% |

The measurement-order contrast after warming A then C, divided by that contrast after warming C then A, was 0.885 in pass 1 and 1.360 in pass 2. These are descriptive interactions from two passes on one host.

All 64 replay signatures matched the prior study, including logit and KV digests, token IDs and final positions. The journal records 16 distinct PIDs and their clean exits. The minimum sampled free memory was 74%, with 0 new swapouts. Production dispatch is unchanged. [Raw per-forward durations and warmup intervals](events.jsonl) · [Scores and allocation counts](results.json)

## Reproduction

From the repository root, replay the scores without model weights using Python 3.

~~~sh
v=validation/performance/m4-q8-head-first-round-factorial-20261203
python3 -B -S "$v/score.py" "$v/events.jsonl"
python3 -B -S -m unittest discover -s "$v"
~~~

For a fresh M4 collection, point the collector at the [pinned Llama snapshot and ordinary build directory](../m4-q8-head-single-20261202/README.md#reproduce), then pass a new output directory. The collector checks the source, executable and weight-file digests.

~~~sh
python3 -B -S "$v/collect.py" "$LLAMA_SNAPSHOT" "$ARMS_BUILD_DIRECTORY" "$NEW_OUTPUT_DIRECTORY"
python3 -B -S "$v/score.py" "$NEW_OUTPUT_DIRECTORY/events.jsonl"
~~~
