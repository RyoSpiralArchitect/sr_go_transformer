# Completion and projection experiments before worker-side SwiGLU

[Main results and definitions](README.md) · [Policies](README.md#what-changes) ·
[How the intervals are measured](README.md#which-wait-is-being-measured)

These observations led to the [placement experiment](ladder.md).
The first comparison changed both the completion mechanism and
the number of projection barriers. The second tried handing
off QKV directly to attention. Keep each comparison separate.
The final two experiments in this note use independently
compiled binaries.

## Actual wake-ups per forward

Values are means over 28 measured dual forwards per arm per trace.
Owner runnable time is the mean **sum** after completion wakes.
It can overlap other workers. R traces the T executable, and V
traces the J executable. Compare within each trace.

| Trace | Policy | Worker wakes | Owner wakes | Owner runnable ms |
| --- | --- | ---: | ---: | ---: |
| R | Z | 899.7 | 874.7 | 1.607 |
| R | W | 899.9 | 225.0 | 0.432 |
| R | P | 564.0 | 544.7 | 1.028 |
| R | C | 563.9 | 141.0 | 0.414 |
| V | Z | 900.0 | 855.4 | 0.748 |
| V | P | 564.0 | 527.3 | 0.499 |
| V | D | 451.8 | 411.6 | 0.407 |
| V | E | 451.9 | 113.0 | 0.145 |

In R for Z the mean 215.779 ms traced step comprised 208.436 ms
parked on worker completions, 1.607 ms runnable after those wakes
and 5.737 ms elsewhere, rounded separately. The traces show no
preemption intervals for the owner inside the monitored parallel
loop in these mixed dual steps. The other time includes work outside
the loop and any unclassified stalls. For W the corresponding means
were 174.269, 0.432 and 4.570 ms. Only durations on the owner are
used in this decomposition. Never add worker wake delays to it.

In R for Z, 18,170 of 25,191 worker wakes ran on a P that
transitioned from idle between the wake and the resume. Median
runnable time was 13.824 µs for those wakes, versus 0.256 µs
for 6,863 wakes on the dispatcher's P without such a transition.
The remaining 158 resumed on another P. This is an association.
The delays above 100 µs in R for Z
spread across all four worker goroutines (598, 602, 592 and 587
events). Worker medians ranged from 9.856 to 10.176 µs. Worker
runnable intervals following observed preemptions in the worker
loop averaged a summed 0.007 ms per forward. The corresponding
summed runnable interval after channel wakes was 48.71 ms,
including overlapping work. Neither sum is lost wall time.

The two [original binary traces](reference.md) also varied widely.
Worker p95 was 34.05 µs for Z and 612.74 µs for F in separate
processes. Timing those traces cannot rank the policies.

## Time along the last callback's path

For each of 56 measured dual forwards per arm, sum the indicated
component across groups. Values below are medians of those sums
in milliseconds. Component medians need not add. The receipts
include the arithmetic means, the send offset, the residual time
outside groups, each phase and the peak entry sample.

| Clock run | Policy | Send to entry | Callback | Finish to join |
| --- | --- | ---: | ---: | ---: |
| G | Z | 3.299 | 115.642 | 0.307 |
| G | W | 3.217 | 111.619 | 0.341 |
| G | P | 1.983 | 115.841 | 0.204 |
| G | C | 1.934 | 112.200 | 0.252 |
| U | Z | 4.834 | 161.976 | 0.296 |
| U | P | 3.533 | 161.067 | 0.218 |
| U | D | 2.613 | 165.041 | 0.179 |
| U | E | 2.819 | 168.859 | 0.256 |

The last-completion approach reduces owner wake counts in both traces. Its
finish-to-join time can still grow. Combining projections removes
both dispatches and joins. Continuing into attention also changes
how the two sessions' heads are assigned. Its additional callback
cost can offset the smaller start lag. Rare stalls matter. In G,
C had a forward with 133.44 ms of accumulated start lag, raising
its mean to 4.50 ms versus Z's 3.78 ms. Every sample is retained.

For G, the median Z forward had 164 groups out of 225 where the
last callback to enter also finished last. Median counts of final
callbacks across the four workers ranged from 54.5 to 58. There
is no obvious fixed worker to penalize. In P the corresponding
counts ranged from 34 to 36 across 141 groups. These counts use
actual worker identities, independent of channel send order.

## Ordinary replay

All percentage changes here are median ratios of paired durations,
expressed relative to the Z in the same quartet. Negative values
mean less time. Each dual comparison uses 24 quartets with all
permutations, two passes, both relative orders and eight extra
same-arm pairs. Each single control has eight quartets. The maximum
metric is the median paired ratio of the maximum within each replay.
It can improve while the single worst observation grows.

| Screen | Policy | Dual elapsed | Wins | Dual CPU | Dual maximum | Single 128 | Single 1,024 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| T | W | −1.40% | 16 | −0.92% | −2.57% | −2.64% | +2.75% |
| T | P | −1.98% | 20 | −1.14% | −4.88% | −4.47% | +1.70% |
| T | C | −2.60% | 16 | −1.78% | −5.18% | −2.59% | −0.46% |
| H | W | −1.05% | 15 | −0.50% | −0.99% | +1.66% | +1.17% |
| H | P | −2.73% | 19 | −0.55% | −4.49% | +0.90% | −0.87% |
| H | C | −2.42% | 17 | −0.61% | −4.77% | +5.21% | −0.69% |
| J | P | +0.90% | 12 | +2.85% | +0.27% | +1.12% | −1.78% |
| J | D | −1.40% | 13 | −2.43% | −0.53% | +2.35% | −2.15% |
| J | E | −0.50% | 13 | +0.66% | +2.21% | +3.20% | −2.41% |

[Screen T](result.json) had 11 major faults, eight in warmups and
three in mixed runs. All occurred in the first two single controls.
[Screen H](readiness.json) used the identical executable with a
separate 12-replay readiness pass. It recorded ten major faults
during readiness and two during the unchanged 200 replays. One
was on the single Z warmup. The other coincided with the 332.52 ms
worst P step during dual replay. Z's worst mixed dual step in H
was 207.20 ms. Neither panel recorded any block input in its 200
replays. The I/O check failed in both. The fault location does
not identify its cause.

P won 20 and 19 of the 24 paired dual comparisons in T and H. It
had a smaller median in both passes and both relative orders of
each. Adding a WaitGroup to P yielded 12 of 24 wins each time.
C/P elapsed was −0.15% and +0.14%. The large drop in owner wake
count did not produce an equally large drop in latency. The
readiness procedure cannot convert a failed panel into a pass.

[J](handoff.json) first [stopped on swap growth](headroom.md) at
90 of 212 replays including the readiness phase. All 630 completed
steps matched, five of six opened parents were rechecked, and no
timing from [that process](interrupted/result.json) enters the table.
A new process started after a fresh stable window with the same
executable. All 212 replays and nine parent checks completed. It
had ten major faults during readiness, then four during the
scheduled dual replays, all in the second pass. No block inputs.
One-minute system load in the two dual passes had medians of
8.81 and 13.36 respectively, on ten logical CPUs. These snapshots
include other activity on the machine.

D led on paired dual elapsed, with −2.82% then +17.64% by pass.
Its 13 wins and +2.35% short single result missed the thresholds.
A repeated D/D pair took 84.78% longer on the second call. The
eight same-arm comparisons in the earlier two screens ranged from
−4.1% to +7.3% in T and −8.1% to +6.2% in H. Background variation
makes it especially difficult to interpret the absolute values in J.
P/Z also changed direction in J. No candidate passed a full screen.

## Independent binaries

The [independent comparison](direct/result.json) used P as the
predeclared exploratory comparison after no screen qualified. It
kept both executables resident and shared only 1,344 MiB of
byte-verified, read-only Q4 values. Z created the mapping. The
first of 108 replays followed two separate model loads. The
executable sources match the corresponding exported policies.

| Sessions | Prompt tokens | Paired elapsed P/Z | Wins | Pass one | Pass two |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 128 | +6.62% | 1/8 | +24.14% | +0.56% |
| 1 | 1,024 | +4.11% | 4/8 | +4.11% | +2.56% |
| 2 | 1,024 | −2.36% | 16/24 | −1.77% | −8.02% |

For two sessions, P took 3.91% less time when first and 1.15%
less when second. Paired process CPU fell 1.94%, typical step
2.15% and maximum 3.79%. The worst mixed step went from 866.45 ms
to 681.88 ms. Every mixed step exceeded 100 ms in both arms. The
eight repeated-arm duration changes ranged from −36.1% to +95.3%.
The one-minute system load ranged from 7.95 to 16.87.

All 3,765 timed major faults occurred in Z. There were 3,759 on
the first forward of the short warmup, five more during warmups,
and one in the first Z/Z dual control. No mixed pair reported a
major fault. There were no block inputs. The I/O rule includes
the warmups and same-arm controls. The number of dual wins and
both single-session comparisons also missed the independent
limits. Retain the failed result regardless of fault attribution.

### Single-session bypass

[Disassembly of the direct binaries](direct/layout.json) shows that
a bypass does not imply byte-identical code. The common
`prefillSelected` symbol grew from 10,752 to 11,392 bytes and the
dense or four-output callback from 128 to 176 bytes. The executor
worker loop and three single-row projection functions had identical
mnemonic sequences. Their instruction words differed. Addresses,
data offsets, and cold paths also affect those counts. The symbol
sizes cannot attribute a measured delay to a particular change.

## Actual stream consumers

The [stream test](live/result.json) used four fresh processes with
one resident at a time, in Z, P, P, Z order. All 60 launches
completed, including 12 warmups. All 96 stream completions matched
the per-prompt signatures across both policies. Each stream reused
1,023 tokens and consumed one prompt token. All 36 two-client
launches produced 16 tokens in eight engine ticks. All 288 of
those ticks served both requests, with no outstanding reservations
or occupied admission slots after release.

All timings below are in milliseconds after priming. First and
gap pool individual stream events. Release measures the time until
the last client in a launch finishes and releases its resources.
Except for p95, values are medians. Each policy has eight measured
single launches and 16 concurrent launches. The actor is local to
the process, with no HTTP or network transport.

| Policy | Streams | First | Gap | Gap p95 | Release |
| --- | ---: | ---: | ---: | ---: | ---: |
| Z | 1 | 86.48 | 84.99 | 116.53 | 702.47 |
| P | 1 | 101.43 | 99.61 | 124.45 | 800.85 |
| Z | 2 | 112.24 | 114.10 | 160.37 | 913.59 |
| P | 2 | 131.82 | 137.52 | 167.13 | 1,076.77 |

| Process | Policy | Single release | Dual release | Dual process CPU | Dual CPU / elapsed |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Z | 699.1 | 909.0 | 3,405.5 | 3.73 |
| 2 | P | 674.4 | 899.5 | 3,398.9 | 3.77 |
| 3 | P | 941.5 | 1,282.1 | 3,738.7 | 2.92 |
| 4 | Z | 800.9 | 948.6 | 3,417.9 | 3.48 |

The final column divides total process CPU by elapsed time over
the measured dual launches in one process. It does not identify
hardware cores. The same P executable varied substantially between
processes two and three despite full overlap. The third process
had one major fault in a measured single launch. No measured
dual launch had a major fault or block input. P did not show a
consistent client latency advantage. These launches are clustered
within processes and include client and actor scheduling.

All four blocks retained exactly 224 MiB of allocated KV pages,
including the 112 MiB prefix cache. The first two single warmups
used 8,394,240 bytes of float arrays. At the first dual launch the
capacity grew to 8,907,264 bytes and stayed there through all
measured launches. A first offline check erroneously expected the
larger value for the two early warmups too. The corrected test
checks all 15 capacities in order, for each process. This
workspace includes the earlier 64-token prefill chunks. Its
capacity differs from that of the fixed-parent decoder.
