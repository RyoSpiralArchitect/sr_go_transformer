# Sharing FP16 values across three query heads on M4

[Fixed-parent plan](protocol.md) · [Decision](result.json) ·
[Time saved and faults](split.json) · [Reproduce](measure.md)

**Adding the value kernel to N reduced paired dual elapsed
time by 9.17% and 9.60% in the two orders.** It won all 48
mixed comparisons with N. Relative to the earlier Z control,
the reductions were 11.06% and 11.00%, with 47 wins. Single
controls changed by less than 0.4% in either direction.

**The decision remains negative.** The reverse process passed all
checks. The forward process failed both I/O checks. Its worst
dual step also took longer, even though the median of the paired
maximum ratios and the pooled p95 both fell. Keep A as an
exportable experiment.

## What runs

The [earlier compact comparison](../waits/README.md) pointed to
the elapsed work inside attention callbacks as one possible
source of slow steps. This experiment targets the value sum only.

- **Z** uses the single-session Gate loan developed on this PR.
- **N** adds grouped QKV, grouped Gate/Up and in-worker SwiGLU
  during eligible two-session forwards. It retains Up and joins
  before Down. It has a 120-byte executor and no extra KV backing.
- **A** keeps N's work division and changes the three-head value
  loop. For each KV page the [Darwin arm64 kernel](attention_three_darwin_arm64.s.txt)
  works on 16 dimensions at a time. Two vector loads supply 16
  FP16 values. Four widening conversions feed 12 vector FMAs,
  four per query head. Each output dimension accumulates tokens
  in the original order. The score calculation and softmax are
  unchanged. Each page writes the same FP32 output buffer.

The [source delta](three.patch.txt) uses an existing gap in the
attention plan to carry one boolean. It requires the two-row
grouping eligibility in N, shared KV with three query heads per
KV head, 128 dimensions, FP16 values and no pending row. This
targets two one-token sessions with post-step lengths in
[1,024, 2,048), the 28-layer Llama 3.2 3B shape and four workers.
The [native hook](attention_three_darwin_arm64.go.txt) requires the
existing fused-multiply-add test. The Go loop remains available
on all other builds, including `purego`. The branch adds no worker,
channel, decoded value cache or scratch array.

The [tests](attention_three_test.go.txt) compare float bits on
all 63,488 finite FP16 encodings, full and partial pages of one
through 32 rows, shifted input and output buffers, two strides
and two different valid context lengths. They check inputs,
guards, plan size and zero allocations on warm attention calls.
These tests make no claim about NaN payloads. In the [synthetic
switch check](switch.json), only dual A invoked the kernel. Its
103,488 calls per replay equal 7 forwards × 28 layers × 2 rows ×
8 KV heads × 33 pages. That counter is disconnected during
checkpoint runs.

## Comparing the three methods

The [forward](forward/hashes.json) and [reverse](reverse/hashes.json)
processes ran in sequence. Each loaded one copy of the same
Q4-mixed checkpoint. There were 171 replays per process, including
readiness, warmups and same-arm controls. All 342 replays and
2,394 forward passes matched the original generated IDs, complete
logit hashes, positions, KV and retained capacities. The three
methods share helpers and the selection is outside the timed
forward. Z and N leave the new flag false. These comparisons
use PR controls. They cannot establish a speed ratio against
main or separate command binaries.

Within each order, every permutation of Z, N and A ran four times
in the mixed dual groups. The [scorer](sweep.py) projects the same
observations onto both comparisons. Each row has 24 dual triples
and eight triples for each of the single controls. Changes are
medians of ratios of paired times. Typical and maximum use the
median and maximum step in each seven-step replay.

| Order | Ratio | Dual | Wins | CPU | Typical | Maximum | Single 128 | Single 1,024 | Failed checks |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Forward | A/Z | -11.06% | 23 | -9.31% | -11.03% | -11.12% | -0.25% | -0.37% | io, readiness_io |
| Forward | A/N | -9.17% | 24 | -9.54% | -9.11% | -9.00% | -0.06% | -0.24% | io, readiness_io |
| Reverse | A/Z | -11.00% | 24 | -9.19% | -10.89% | -11.37% | -0.05% | -0.11% | none |
| Reverse | A/N | -9.60% | 24 | -9.52% | -9.16% | -9.38% | 0.06% | 0.07% | none |

The forward run had 11 major page faults during readiness, eight
on Z and two on A at 128 tokens and one on Z at 1,024. The two
additional faults occurred in pass two on single 1,024-token A,
group 1 step 2 and group 4 step 5. That cell does not execute
the new value kernel. There were no dual faults, block inputs
or swap growth. The reverse process had no recorded faults or
block inputs. The [checks](protocol.md) cover all three arms
including the singles. The process counters cannot identify what
caused the faults. We retain every observation and both failures.

### Two sessions at 1,024 tokens

| Order | Arm | Total s | p50 ms | p95 ms | Worst ms | Over 100 ms | Allocation B | Aggregate tokens/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Forward | Z | 18.768 | 111.38 | 120.54 | 146.80 | 168 | 7342048 | 17.90 |
| Forward | N | 18.583 | 109.44 | 129.83 | 157.51 | 167 | 7342048 | 18.08 |
| Forward | A | 16.816 | 99.39 | 106.19 | 159.64 | 57 | 7342048 | 19.98 |
| Reverse | Z | 18.676 | 112.15 | 117.86 | 137.35 | 168 | 7342048 | 17.99 |
| Reverse | N | 18.419 | 109.75 | 117.12 | 171.53 | 164 | 7342048 | 18.24 |
| Reverse | A | 16.624 | 99.45 | 104.41 | 128.72 | 72 | 7342048 | 20.21 |

Times above pool the 168 mixed steps per arm and order. The rate
counts both tokens in a dual forward and divides by total elapsed
time. Allocation is the median across 24 seven-step replays.

A's slowest forward-order step (159.64 ms) and N's slowest
(157.51 ms) came from the same triple in pass 2, group 10. Its
order was Z, N, A. The seven-step totals were 796.620, 964.836
and 964.513 ms. CPU time divided by wall time was 3.76, 3.39 and
3.37 respectively. This was the only A loss to Z. The neighboring
A replays took 696.025 and 691.531 ms. No faults were recorded in
those groups. The [peak observations](split.json) retain the
other two arms in each arm's worst group. The records alone
cannot identify the source of the slowdown.

### What the two changes contribute

The same [24 mixed triples](split.py) in each order let us add
absolute savings across the two changes. We subtract the later
version's total time from the earlier version's. Positive values
in seconds mean savings. The percentages are median changes in
time, with negative values indicating savings. They do not add.

| Order | Change | First step | Next six | Seven steps | Leave one out | Total saved s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Forward | Z → N | −2.23% | −1.93% | −1.97% | −2.00% to −1.94% | 0.186 |
| Forward | N → A | −9.50% | −9.14% | −9.17% | −9.19% to −9.16% | 1.767 |
| Forward | Z → A | −11.38% | −10.91% | −11.06% | −11.10% to −11.01% | 1.953 |
| Reverse | Z → N | −2.01% | −2.07% | −1.94% | −1.97% to −1.91% | 0.257 |
| Reverse | N → A | −9.07% | −9.29% | −9.60% | −9.64% to −9.56% | 1.795 |
| Reverse | Z → A | −10.80% | −11.04% | −11.00% | −11.09% to −10.90% | 2.052 |

Nothing is removed from the decision. The range shows how much
the median moves when omitting one mixed triple at a time. These
are correlated observations from two processes.

### Single controls

| Order | Tokens | Arm | Total s | p50 ms | p95 ms | Worst ms | Over 100 ms |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Forward | 128 | Z | 4.243 | 76.23 | 80.80 | 93.51 | 0 |
| Forward | 128 | N | 4.253 | 76.27 | 81.27 | 83.05 | 0 |
| Forward | 128 | A | 4.230 | 76.21 | 80.21 | 81.97 | 0 |
| Forward | 1,024 | Z | 4.563 | 81.36 | 92.40 | 106.30 | 1 |
| Forward | 1,024 | N | 4.505 | 81.02 | 88.34 | 88.93 | 0 |
| Forward | 1,024 | A | 4.500 | 80.46 | 87.86 | 88.19 | 0 |
| Reverse | 128 | Z | 4.220 | 73.41 | 86.27 | 110.31 | 2 |
| Reverse | 128 | N | 4.152 | 73.35 | 76.87 | 85.60 | 0 |
| Reverse | 128 | A | 4.148 | 72.77 | 80.87 | 82.08 | 0 |
| Reverse | 1,024 | Z | 4.453 | 78.21 | 83.30 | 87.00 | 0 |
| Reverse | 1,024 | N | 4.467 | 77.52 | 84.89 | 101.37 | 1 |
| Reverse | 1,024 | A | 4.448 | 77.80 | 83.34 | 88.92 | 0 |

Each row includes all 56 mixed single steps. None of the A
singles exceeded 100 ms. At 1,024 tokens in reverse, the slowest
A step took 88.92 ms compared with 87.00 ms for Z. The result
does not guarantee unchanged single-session tails.

### Memory across the three conditions

Every mixed condition retained the same capacity and had the
same median allocation across Z, N and A in both orders. The
following counts are bytes unless indicated.

| Sessions | Prompt | Float workspace | KV backing | Median allocated | Median allocations |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 128 | 638,464 | 18,350,080 | 3,671,024 | 10 |
| 1 | 1,024 | 652,400 | 121,110,528 | 3,671,472 | 10 |
| 2 | 1,024 | 1,288,304 | 242,221,056 | 7,342,048 | 13 |

Allocation covers a seven-step replay. Some replays recorded
one additional allocation of 112 bytes. Retained capacity
and cumulative allocation measure different things. Neither
is process RSS.

## Inside a forward

The [diagnostic protocol](profile.md) compares A with N directly.
The [Go trace](trace/result.json) used the exact three-way binary,
and the [job timestamps](clocks/result.json) used a separate build.
Both loaded fresh models one at a time. Each process checked 20
more replays and 140 forwards, including its warmups. Each cell
below uses 28 measured forwards per arm in each process.

| Sessions | Arm | Groups | Wakes | Wake p50 µs | Wake union ms | Owner ready ms | Entry ms | Body ms | Attention ms | Join ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | N | 141 | 564.00 | 6.98 | 2.438 | 0.425 | 2.122 | 95.559 | 22.220 | 0.166 |
| 2 | A | 141 | 563.96 | 6.91 | 2.466 | 0.423 | 2.158 | 86.227 | 13.939 | 0.158 |
| 1 | N | 113 | 451.79 | 7.23 | 1.987 | 0.342 | 1.747 | 72.873 | — | 0.136 |
| 1 | A | 113 | 451.96 | 7.10 | 1.950 | 0.345 | 1.725 | 72.919 | — | 0.139 |

Wakes are worker wake counts per forward. Wake p50 is per such
event. Wake union is median time per forward within the layers
with at least one notified worker waiting to start. Owner ready
is mean time per forward that the caller was runnable after a
completion notice. Wakes and owner ready include the vocabulary
projection. The trace reducer cross-checks both event walks.

The last four columns use only the separate job-clock process.
They are **means of per-forward sums** for the last finisher in
each group. Entry is measured from the send until callback
entry, and join from callback exit to the caller's join. Body
contains elapsed callback time, including possible descheduling
or stalls. The attention column is the attention part of body.
The single-session path combines QKV and attention, so there is
no separate attention column for those rows.

A kept N's 141 dual groups. The worker wake counts differed by
one event in 28 forwards (15,792 for N and 15,791 for A). Median
time with at least one pending worker wake increased by 0.028 ms.
Within it, the median per-forward sum when the caller was waiting
and no worker was running was 10.37 µs for N and 10.59 µs for A.
Both measurements are confined to the layers. Individual worker
goroutines accounted for 24.69–25.29% of the total worker wake
delay in N and 24.82–25.14% in A. The trace gives no indication
of a persistent bottleneck on one goroutine. It cannot identify a
particular physical core.

With job clocks, the last finisher's attention time fell 37.27%.
Across all four jobs the mean attention time fell from 21.924 to
13.756 ms (37.25%). Of the 9.332 ms difference in mean callback
body time for the last finisher, 8.281 ms was in attention. Its
send-to-entry and join times changed by less than 0.04 ms each.
The ordinary comparison measures speed. These independent readings
locate where work changed. They cannot explain any particular
ordinary step.

### Slow and fast steps

We also [split the steps](quarters.json) as in the previous
[waiting-time analysis](../waits/occupancy.py). Select the seven
fastest and seven slowest of the 28 dual steps for each arm and
each diagnostic by whole-step elapsed time. These tables show
the slow mean minus the fast mean in milliseconds, except where
marked in microseconds. Each instrument
has its own ordering. All steps remain in the comparison above.

The first table uses non-overlapping intervals within the layer
loop while the owner was blocked on completion, plus the time the
owner spent ready after a notification. Partial means that one
to three workers were running with no pending wake. Overlap means
a wake coincided with a running worker. Wake only and preempt only
count time with no worker running. Wall also includes work outside
these intervals.

| Source | Arm | Wall | Four running | Partial | Overlap | Wake only µs | Owner ready | Preempt only µs |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| trace | N | 2.441 | 0.031 | 2.200 | 0.036 | -0.192 | 0.022 | 0.000 |
| trace | A | 0.895 | 0.063 | 0.512 | -0.001 | 0.082 | 0.014 | 0.000 |

The second table follows the last callback to finish in each
group, plus the mean over the four jobs. The two attention columns
are parts of the work times, reported for the last finisher and
for the four-job mean. They are already included in Body and Mean
job respectively.

| Source | Arm | Wall | Entry | Body | Join | Mean job | Attention last | Attention mean |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| clocks | N | 5.045 | -0.145 | 5.147 | 0.005 | 1.868 | 1.148 | 0.433 |
| clocks | A | 0.515 | -0.025 | 0.348 | -0.001 | 0.168 | 0.060 | 0.043 |

For both arms, more time with one to three workers running accounted
for most of the slow versus fast difference in the trace. With the
job clocks, N had a 5.045 ms spread. A had a 0.515 ms spread.
The following table separates the last finisher's work in the
same clock run. The two means use all 28 forwards. Savings are N
minus A. The spreads are the slow seven minus the fast seven,
using the same whole-step selections across all phases. Values
are in milliseconds, rounded after subtraction.

| Phase | N mean | A mean | Savings | N spread | A spread |
| --- | ---: | ---: | ---: | ---: | ---: |
| QKV | 9.946 | 9.786 | 0.159 | 0.652 | 0.048 |
| Attention | 22.220 | 13.939 | 8.281 | 1.148 | 0.060 |
| O | 5.963 | 5.897 | 0.066 | 0.328 | 0.031 |
| Gate/Up | 31.867 | 31.319 | 0.549 | 1.971 | 0.085 |
| Down | 17.582 | 17.336 | 0.246 | 0.957 | 0.080 |
| LM head | 7.980 | 7.951 | 0.030 | 0.091 | 0.043 |

Gate/Up took the most time in both arms. The slower N steps
also spent more time in Gate/Up and Down. Their math is identical
between N and A. Those differences illustrate why the clock run
alone cannot attribute the full gain to the kernel. These small
groups do not establish an improvement in the worst case.

## Longer requests on one engine

We ran [a separate stream experiment](streams.md) because A
reduced the dual median against both references in both orders.
[All 69 launches](sustained/result.json) used one loaded engine.
The common 1,023-token prefix was cached before launching the
mixed requests. Each prompt had one additional token. Selection
is confined to the test actor between fully released launches.

The 114 streams produced 7,296 tokens after prefix priming. Every
stream matched the previous 64-token ID and text digests as well
as the first eight ID digests. Both tables exclude the three
warmups and three same-arm pairs. The first table uses medians of paired
ratios for the same 12 dual and eight single groups per comparison.
Release includes waiting for every consumer and for all requests
to release. Arrival times use the later client. Maximum is the
longest inter-token gap in one launch.

| Sessions | Ratio | Release | Wins | First | Eighth | Tokens 9–64 | Final | CPU | Maximum |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | A/Z | -11.46% | 12 | -11.33% | -11.55% | -11.36% | -11.46% | -9.73% | -12.72% |
| 2 | A/N | -9.47% | 12 | -8.93% | -9.68% | -9.39% | -9.47% | -9.78% | -9.41% |
| 1 | A/Z | 0.45% | 2 | -0.21% | -0.15% | 0.56% | 0.45% | 0.12% | 2.91% |
| 1 | A/N | -0.02% | 4 | 0.03% | -0.08% | 0.15% | -0.02% | 0.13% | 1.21% |

| Sessions | Arm | Paired / all ticks | Total s | Gap p50 ms | Gap p95 ms | Largest gap ms | Aggregate tokens/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | Z | 768/768 | 89.857 | 116.85 | 118.52 | 151.06 | 17.09 |
| 2 | N | 768/768 | 88.044 | 114.48 | 115.95 | 145.30 | 17.45 |
| 2 | A | 768/768 | 79.692 | 103.61 | 105.43 | 125.68 | 19.27 |
| 1 | Z | 0/512 | 44.406 | 86.97 | 88.44 | 106.70 | 11.53 |
| 1 | N | 0/512 | 44.571 | 87.03 | 89.07 | 116.75 | 11.49 |
| 1 | A | 0/512 | 44.559 | 87.06 | 88.63 | 110.91 | 11.49 |

For the 12 dual triples, median release times by arm were 7.484 s
for Z, 7.327 s for N and 6.640 s for A. The paired reductions
persisted through token 64. Against Z the two pass medians were
11.43% and 11.46% shorter, and splitting by execution order gave
11.37% and 11.52%. Against N the corresponding reductions were
9.57% and 9.32%, then 9.44% and 9.47%. Each same-arm control had
the second run slightly slower, by 0.17% for A, 1.28% for Z and
0.83% for N.

Single-session release time increased by 0.45% relative to Z.
The largest single gap also increased from 106.70 to 110.91 ms.
Relative to N, A's single release time was essentially unchanged.
No single launch used the dual kernel.

Every dual tick in the mixed groups advanced both requests.
Across all launches, including controls, 4,416 ticks produced
7,296 tokens with 2,880 paired ticks. No major faults, block
inputs or swap growth occurred during these measurements.
The peak float workspace was 8,907,776 bytes for each version.
Peak KV was 224 MiB including the 112 MiB prefix in every case.
These measurements cover one engine with an already primed
prefix. They exclude loading and the first full prefill.

## Standalone check

The [exported A command](cli/result.json) ran offline with no
selector, probes or timers in the forward pass. Starting from a
fixed 1,024-token prompt, its entire 64-token JSON response matched
the saved main response byte for byte. Peak RSS was 2,197,504,000
bytes (2.047 GiB) for this process, including load, prefill and
generation. The single session leaves the new two-row path inactive.
This is a regression check on one prompt. It does not measure a
change in RSS or general output quality.

The [two-client loopback check](http.json) used the same A
executable. The first client launch stopped before sending a
generation request because the test directory lacked the saved
signature file. We kept that failure and copied the checked
[original signatures](../waits/live/result.json) into the fixture.
With one priming request followed by two simultaneous streams,
both eight-token ID digests matched, 7 of 9 ticks served both clients,
and the two prompts reused a total of 2,046 prefix tokens.
All three requests were released. Active requests, admission
usage and reserved KV returned to zero. The server shut down
cleanly. This checks functionality only.

On the exported tree, Go 1.27.1 for Darwin arm64 passed the race
suite, vet, ordinary and pure Go tests with cgo disabled, the CLI
smoke test, 93 script tests and eight isolated probe builds.
Go 1.22.12 passed the direct value and executor layout tests and
vet. Both Go versions cross-compiled the Linux amd64 test binary.
We did not run that binary on an Intel host.

[Reproduction instructions](measure.md) include regenerating the
ordinary patch, offline checks and fresh M4 collection. The
[standalone source hashes](sources.json) cover every changed Go
and assembly file in the export. Private checkpoint files,
snapshots, binaries and raw Go traces stay outside this tree.
