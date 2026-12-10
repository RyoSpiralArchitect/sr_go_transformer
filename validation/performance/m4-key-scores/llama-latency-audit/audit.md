# Archived Llama Gate/Up latency audit

Descriptive audit of all eight supplied pairs. No new M4 measurement. The historical advancement gate and production selection are unchanged.

Reference archive: `3b7ede2c4e194aad86e597d2fc8f6a8a5fdd5193`.

Journal SHA-256: `c624e3f2f5bbc16d7c13219280444136c65f9c65679fa67728d105e056cc90da`.

Receipt SHA-256: `007f4278fa90a986bd5b916c9171938f23f7461a911ec4a7fe1ef851e3b10688`.

Both inputs match the reference bytes: **True**.

## Separate endpoints

Every ratio is candidate B / baseline A. Aggregation is the median of the four pair ratios, not a ratio of pooled totals.

| Prefix | Endpoint | Paired median B/A | B shorter | AB median | BA median |
| --- | --- | ---: | ---: | ---: | ---: |
| 128 | total | 0.997794203 | 2/4 | 0.947135977 | 1.002360495 |
| 128 | median | 0.977857457 | 4/4 | 0.986389891 | 0.970293714 |
| 128 | maximum | 1.087341492 | 1/4 | 0.893843048 | 1.095460705 |
| 1024 | total | 0.926428505 | 4/4 | 0.936396158 | 0.908938422 |
| 1024 | median | 0.978073656 | 4/4 | 0.917953140 | 0.980189231 |
| 1024 | maximum | 0.919065352 | 4/4 | 0.971229349 | 0.743185951 |

## Pair distributions

All times are milliseconds. A and B are identified by variant, even in BA pairs. Maxima are observations from seven steps, not population tail quantiles.

| Prefix | Pair | Order | A total | B total | A median | B median | Median B/A | A max | B max |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 128 | 1 | AB | 525.717291 | 534.513667 | 74.992708 | 74.441792 | 0.992653739 | 76.117042 | 89.160500 |
| 128 | 2 | BA | 530.046625 | 518.839459 | 75.827792 | 73.976750 | 0.975588871 | 76.061333 | 76.314042 |
| 128 | 3 | BA | 548.261248 | 562.441875 | 78.402708 | 75.658500 | 0.964998556 | 80.259416 | 95.316000 |
| 128 | 4 | AB | 608.196290 | 533.716458 | 78.142416 | 76.589417 | 0.980126043 | 124.831958 | 76.937125 |
| 1024 | 1 | AB | 600.327040 | 597.579582 | 87.030416 | 86.480833 | 0.993685162 | 89.368208 | 87.252083 |
| 1024 | 2 | BA | 605.918169 | 591.065959 | 85.505625 | 85.327458 | 0.997916313 | 99.915334 | 87.125500 |
| 1024 | 3 | BA | 718.364541 | 605.142209 | 89.539625 | 86.178500 | 0.962462150 | 151.361875 | 92.993500 |
| 1024 | 4 | AB | 722.230584 | 633.662666 | 102.613542 | 86.423292 | 0.842221117 | 116.853416 | 112.896458 |

## Exact descriptive decomposition

For median m, U = sum(max(t-m,0)) and L = sum(max(m-t,0)); total = 7m + U - L. All following changes are B minus A, in milliseconds. U is an upper spread measure; it is not measured OS delay or identified time wasted.

| Prefix | Pair | Total change | 7 × median change | Upper excess change | Negative lower deficit change |
| --- | ---: | ---: | ---: | ---: | ---: |
| 128 | 1 | +8.796376 | -3.856412 | +16.004790 | -3.352002 |
| 128 | 2 | -11.207166 | -12.957294 | +4.258294 | -2.508166 |
| 128 | 3 | +14.180627 | -19.209456 | +31.228125 | +2.161958 |
| 128 | 4 | -74.479832 | -10.870993 | -63.049295 | -0.559544 |
| 1024 | 1 | -2.747458 | -3.847081 | -2.940459 | +4.040082 |
| 1024 | 2 | -14.852210 | -1.247169 | -14.182208 | +0.577167 |
| 1024 | 3 | -113.222332 | -23.527875 | -86.297416 | -3.397041 |
| 1024 | 4 | -88.567918 | -113.331750 | -4.370000 | +29.133832 |

## Replay chronology and every step

The replay ordinal counts Gate/Up replays only. Other measurements, CPU profiles, stage replays, and additional prefill occurred between panels. There are no wall-clock timestamps to reconstruct gaps. Step order is preserved below; JSON also contains sorted values, quartiles and MAD.

| Prefix | Pair/order | Gate replay | Variant | Step 1 | Step 2 | Step 3 | Step 4 | Step 5 | Step 6 | Step 7 |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 128 | 1/AB | 1 | A | 74.992708 | 76.117042 | 74.445750 | 74.914958 | 74.833667 | 75.291833 | 75.121333 |
| 128 | 1/AB | 2 | B | 74.441792 | 89.160500 | 76.180167 | 75.541583 | 73.120292 | 73.282042 | 72.787291 |
| 128 | 2/BA | 3 | B | 73.479708 | 72.156708 | 72.646500 | 73.976750 | 75.043709 | 76.314042 | 75.222042 |
| 128 | 2/BA | 4 | A | 74.802208 | 75.820667 | 75.721333 | 75.827792 | 76.061333 | 75.983042 | 75.830250 |
| 128 | 3/BA | 5 | B | 74.870792 | 95.316000 | 89.535791 | 75.658500 | 76.391083 | 75.135167 | 75.534542 |
| 128 | 3/BA | 6 | A | 76.296584 | 80.259416 | 79.363291 | 77.845708 | 78.624666 | 77.468875 | 78.402708 |
| 128 | 4/AB | 7 | A | 77.375708 | 77.296792 | 124.831958 | 94.154500 | 78.142416 | 77.495041 | 78.899875 |
| 128 | 4/AB | 8 | B | 75.600583 | 75.151667 | 76.937125 | 76.609000 | 76.589417 | 76.196750 | 76.631916 |
| 1024 | 1/AB | 9 | A | 80.906292 | 82.435958 | 84.575625 | 89.368208 | 87.030416 | 87.470125 | 88.540416 |
| 1024 | 1/AB | 10 | B | 81.842750 | 83.138750 | 85.327708 | 86.673417 | 86.864041 | 87.252083 | 86.480833 |
| 1024 | 2/BA | 11 | B | 80.382667 | 82.046292 | 84.778833 | 85.435209 | 85.327458 | 85.970000 | 87.125500 |
| 1024 | 2/BA | 12 | A | 80.866292 | 82.403292 | 83.895542 | 85.505625 | 86.308792 | 87.023292 | 99.915334 |
| 1024 | 3/BA | 13 | B | 81.022042 | 84.228500 | 86.054083 | 86.178500 | 86.718292 | 87.947292 | 92.993500 |
| 1024 | 3/BA | 14 | A | 91.640833 | 88.440750 | 89.539625 | 87.675166 | 88.669125 | 121.037167 | 151.361875 |
| 1024 | 4/AB | 15 | A | 110.386167 | 116.853416 | 114.893083 | 102.613542 | 93.864292 | 92.467334 | 91.152750 |
| 1024 | 4/AB | 16 | B | 89.580125 | 85.889250 | 85.907417 | 86.423292 | 86.715333 | 86.250791 | 112.896458 |

## Post hoc sensitivity, without deleting observations

Remove one maximum from each arm symmetrically (six remaining steps), and separately leave out each pair. These alternative summaries cannot replace the frozen endpoint. JSON additionally contains every matched-position omission and position-matched ratio.

| Prefix | Symmetric remove-one-max total ratio | Leave-one-pair-out total range | Leave-one-pair-out median range |
| --- | ---: | ---: | ---: |
| 128 | 0.982655408 | 0.978856264–1.016732141 | 0.975588871–0.980126043 |
| 1024 | 0.949590222 | 0.877368918–0.975488093 | 0.962462150–0.993685162 |

## Historical gate

The original rule requires sum-based paired median B/A ≤ 0.98, at least 3/4 faster pairs, and both AB and BA medians < 1 at both prefixes, with exact outputs and the grouped-call checks. It advances only to ordinary confirmation, never directly to production. Its original sum-of-seconds arithmetic is retained, including rounding at the threshold.

- 128: **fail**.
- 1024: **pass**.
- Both prefixes: **fail**.

## Interpretation limits

- 4 paired replays per prefix, one resident; steps are not independent replicates.
- sum of seven prefillBorrowed call timers, not complete replay or HTTP latency.
- median is observed central latency, not pure compute; excess and maxima do not identify OS stalls.
- seven-step maxima and spreads are descriptive; no population p95/p99 or tail attribution.
- recorded SHA-256 equality and token IDs verified; original tensors not re-executed.
- calls counts grouped helper invocations; baseline 0 does not mean zero worker dispatches.
- CPU and stage profiles are different replays, not traces of a slow gate_trial step.
- No production selection; the frozen total-based advancement gate remains authoritative.

The matched median aggregates do not establish a constant 2.2% compute speedup. At 1,024 tokens, pair 4's baseline median is elevated across multiple steps; at 128 tokens, candidate maxima are longer in three of four pairs. Neither observation identifies dispatch, memory traffic, or OS scheduling as the cause.

The next experiment is specified in [llama-latency-protocol.md](https://github.com/RyoSpiralArchitect/sr_go_transformer/blob/audit/llama-gate-up-latency-20261210/validation/performance/m4-key-scores/llama-latency-protocol.md).
