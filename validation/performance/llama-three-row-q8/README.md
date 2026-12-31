# Three-input Q8 vocabulary projection on Apple M4

[Main at the start of this study](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/0a02e8f6a9147e4db1c7cfbf00de7a9f566876d7)
can admit two overlapping requests and mix one decode row with two
prompt rows. If only the first stream needs logits, the output head
projects one normalized 3,072-value vector. The usual one-row Llama
kernel computes two vocabulary entries per dot. A four-output NEON
kernel already handles a mixed tick with two input rows.

This study enables the same four-output kernel on a three-input tick
in a private test build. **The change is confined to the experiment.**
The input budget, KV allocation, Q4 kernels and all serving defaults
stay the same.

**Held.** The isolated kernel reduced elapsed time in 24/24 pairs.
The two affected generation cohorts missed eight criteria in total.

## Isolating the output head

D uses the existing dispatch. P extends eligibility to a three-input
tick with two sessions and one selected row. Both require opted-in
coalescing, four workers, Darwin arm64 native arithmetic, the narrow
input check and a 128,256 × 3,072 Q8 head. Both use a mixed prefill
cap of two except for the explicit one-row control.

We kept the [admission inputs](../llama-partial-admission/inputs.json)
and Llama 3.2 3B model files, used Q4-mixed weights and FP16 KV, and
admitted the follower one tick later in paired cases. The numerical probe replayed 22
cases. All 42 streams matched the [reference](../llama-partial-admission/)
on 336 full logit digests, final committed KV, positions, generated
IDs, text and completion. Tick shapes, copy counts, peak KV pages,
workspace size and release agreed with the schedule. Four additional
checks exchanged the selected cache slot and verified positive zero
in every unused output element.

With eight shared IDs the leader needs the four-output path on three
ticks, with just BOS on seven. Across both prompt orders P took this
route 20 times and D took it zero times. Both used the existing
two-input route 14 times in the one-row controls. The 20 recorded
normalized vectors contain 17 distinct bit patterns. The first
three for AH recur for AC because the leading prompt is A in both.
The comparison retains that multiplicity.

A new process loaded the same model. Each native output and the
portable projection matched all 128,256 entries by digest. Each
timed pass used 20 vectors, preallocated guarded output rows and
a rotating first vector. The order was DP PD PD DP repeated six
times after a conditioning pair. Buffer poisoning and verification
were outside the timed interval. All 1,000 loop projections including
conditioning were checked. Each native dispatch allocated once in
a separate warmed allocation check.

| Time per vector | D median | P median | Median paired change | P faster | First / last 12 | DP / PD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Elapsed | 22.125 ms | 15.190 ms | −29.94% | 24/24 | −29.97% / −29.16% | −29.94% / −29.61% |
| Process CPU | 74.364 ms | 47.742 ms | −35.14% | 24/24 | −35.80% / −34.25% | −35.55% / −34.83% |

The change is the median of within-pair P/D ratios minus one. CPU
time sums user and system time across the process. The median of
the paired elapsed differences is 6.407 ms saved per eligible call.
This passed the [predeclared projection criteria](protocol.txt).

## Concurrent generation

A separate actor binary ran one conditioning pair with eight shared IDs,
then eight measured pairs for each of five cohorts. Each request generated
eight tokens from 64 input IDs. For paired cases, both streams were queued
before the actor started. The actor admitted the second stream after the
first tick. Clocks start at actor launch and exclude tokenization and HTTP.
The timing binary omits the numerical probe's logit hashes and activation
capture.

The primary endpoint for each affected group is the sum of the first four
leader gaps with eight shared IDs and all seven gaps with BOS alone. The
three remaining groups are unchanged route controls. DP runs the current
dispatch first and PD runs it second.

| Shared IDs | Leader window | D | P | Change | Wins | First / last four | DP / PD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 1 to 5 | 799.95 ms | 854.06 ms | +3.88% | 3/8 | +6.78% / −7.54% | +6.67% / −4.61% |
| 1 (BOS) | 1 to 8 | 1562.97 ms | 1630.34 ms | −0.51% | 4/8 | +5.55% / −0.51% | −2.70% / +6.49% |
| 15 | 1 to 8 | 966.84 ms | 897.13 ms | −4.37% | 5/8 | −14.58% / −1.91% | −9.37% / −1.26% |
| single | 1 to 8 | 879.03 ms | 885.14 ms | +1.43% | 4/8 | +1.43% / −0.87% | −2.89% / +3.45% |
| 8, cap 1 | 1 to 8 | 975.00 ms | 907.16 ms | −0.36% | 4/8 | +5.30% / −8.49% | −8.36% / +9.88% |

All other endpoints are paired changes. Negative values mean less elapsed time.

| Shared IDs | Leader first | Follower first | Leader eighth | Follower eighth | Both eighth¹ | Max leader gap | Max gap² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | +0.91% | +1.84% | +2.35% | +3.09% | +3.09% | +5.79% | +5.79% |
| 1 (BOS) | +2.15% | +0.92% | +1.16% | −0.74% | −0.74% | −3.57% | −3.57% |
| 15 | −3.15% | −3.03% | −2.05% | −1.77% | −1.77% | −7.36% | −7.37% |
| single | +0.79% | — | −0.06% | — | — | +2.81% | — |
| 8, cap 1 | −7.26% | −5.64% | −5.80% | −3.22% | −3.22% | −3.82% | −2.55% |

¹ The later of the two eighth-token events. ² The largest interval between
successive tokens on either stream.

Individual leader gaps, each scored separately.

| Shared IDs | 1→2 | 2→3 | 3→4 | 4→5 | 5→6 | 6→7 | 7→8 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | +2.01% | +0.56% | +3.37% | +7.53% | +4.76% | +2.87% | +7.87% |
| 1 (BOS) | +0.43% | −1.31% | −0.09% | +3.19% | −1.91% | +1.02% | +5.27% |
| 15 | −17.08% | −11.16% | −7.51% | −7.81% | −0.49% | +3.03% | −3.65% |
| single | +4.97% | −0.13% | −2.05% | −0.72% | +0.93% | +1.06% | −2.38% |
| 8, cap 1 | −3.03% | −4.83% | −3.75% | −0.14% | +1.59% | −2.06% | +5.10% |

**Eight criteria missed.** Each of the two affected groups missed all
four criteria below. Both passed the second-half check. All three
unchanged route controls met their limits.

| Criterion | Required | 8 shared IDs | BOS only |
| --- | ---: | ---: | ---: |
| Primary interval change | ≤ −2% | +3.88% | −0.51% |
| Shorter pairs | ≥ 6/8 | 3/8 | 4/8 |
| First half interval change | < 0% | +6.78% | +5.55% |
| Follower first-token change | ≤ 0% | +1.84% | +0.92% |

With eight shared IDs the first four gaps were 6.78% longer in the first
half and 7.54% shorter in the second. Running D first gave +6.67%, and
running P first gave −4.61%. The five cohorts include three controls with no
change in three-input dispatch. Their leader spans also moved. These
observations cannot establish that the additional branch caused the observed
slowdown.

A descriptive split within the eight-ID group puts the first three eligible
gaps at +2.69% in total (3/8 shorter). Even the fourth gap, where both
streams request logits and the new route does not run, moved by +7.53%.
These were exploratory checks after scoring. All eight pairs are retained,
including the +64.09% pair in the first-four-gap endpoint.

## Interpreting the size of the effect

The [earlier cap comparison](../llama-three-row-screen/) changed
the number of prompt rows per mixed tick. With eight common IDs,
the paired increase in the first four leader gaps summed to a
median 376.04 ms. Dividing each paired increase by three eligible
ticks gives a median 125.35 ms per call. The fourth gap also includes
a second requested output row, outside this experiment's scope.
With only BOS in common, the corresponding figure over seven gaps
was 71.42 ms per call. The [window calculation](cost_windows.py)
uses only the earlier actor records.

Those figures describe a different trial. They help put the 6.407 ms
isolated saving in context. They cannot predict a serving speedup, or
separate all of the work in a three-input tick. No HTTP, cold start,
new model quality or throughput claim follows from these measurements.

## Evidence and reproduction

[Reproduction instructions](replay.md) cover offline validation, exact
probe builds and fresh local collection. The [study manifest](study.json)
pins the schedules, collector, test code and [observations](observations.json.gz).
Each completed run includes the preflight samples with monotonic times,
in-run samples, the Go test output and exit status. Model and prompt
digests matched before and after each run. Stored vector digests bind
the replay to the private capture at collection. A fresh capture needs
the original weights. This archive excludes the weights, raw activation
vectors and absolute machine paths.

The [first readiness wait](initial-wait.jsonl.gz) expired before any
process loaded a model. These 297 samples span 1,801.06 seconds. Times
are microseconds relative to the first UTC sample. The lowest observed
one-minute load was 13.9, above the ceiling of 10. This separate wait
precedes the five-sample preflight. The ceiling applies
at launch. AC power, memory, free space and swapouts remain guarded
through exit. Background activity varied during these runs.

| Stage | Go duration | Host samples | Highest preflight load | Highest live load | Lowest availability | Swapout change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Numerical | 183.71 s | 68 | 9.26 | 43.84 | 78% | 0 |
| Head only | 43.60 s | 22 | 8.90 | 16.76 | 76% | 0 |
| Actor | 484.89 s | 168 | 7.39 | 24.71 | 80% | 0 |

Load is the macOS one-minute load average. Availability is the
percentage reported by `memory_pressure -Q`. The table includes all
preflight, start, live and end samples. No live sampling gap exceeded
3.07 seconds. The numerical run supplies no performance result.

The study manifest pins the [original collector](measured/collect.py.txt).
Its stage transition checked the preceding Go logs but could accept
incomplete asset checks. All three original stages have complete
matching records. The [collector for new runs](collect.py) additionally
requires the exact build, model, input and result files before advancing
and rechecks these prerequisites after waiting.
