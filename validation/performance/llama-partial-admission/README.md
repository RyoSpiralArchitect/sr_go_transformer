# Partial prompt reuse at admission on Apple M4

An earlier request may have finished its first 16 input rows by the time
the actor admits a second prompt. If the first 15 IDs agree, the next
request can start at position 15 with independent KV pages. The actor
does this once at admission and stops comparing at the first mismatch.
Even identical later IDs have a different history.

The [reference](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/3252e0a662ceb61ed0c8ac544d61f4c4a7d543b8)
is the paired policy in [#126](https://github.com/RyoSpiralArchitect/sr_go_transformer/pull/126).
The [candidate](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/e0b473b206be6dbddb169224581a8d3711d02aea)
changes admission only. Both engines have `-coalesce-prefill` enabled
and retained prefix storage disabled. Both reserve full independent KV
capacity before any work is shared. The setting is off by default.
Keep it within a [single trust boundary](../../../docs/PREFIX_CACHE.md#in-flight-reuse)
because elapsed time and counters can reveal a prefix length.

## Workload

Llama 3.2 3B with Q4-mixed weights, FP16 KV, Go 1.27.1, four Go Ps,
four workers and two slots on one M4. The prompts come from the same
local corpus as the [paired study](../llama-paired-streams/). The
tokenizer was checked with both production binaries. All timed prompts
contain 64 IDs. Each request generates eight tokens with greedy sampling.

- A and H first differ at their ninth ID. A and J differ at their 16th.
  After the changed word, matching tokens cannot be reused.
- A and C share the beginning-of-sequence token alone. A and B share
  every ID except the final one. Single A is a separate control.
- The [frozen protocol](protocol.txt) requires the follower to improve
  by at least 3% with 12 or more wins in 16 pairs at both 8 and 15
  shared IDs. It also checks the leader, completion, gaps, controls
  and memory before any serving decision.

Every change below is the median of within-pair time ratios minus one.
A negative value means less time. The absolute times are separate
medians for the two arms. The maximum gap is the longest wait between
consecutive events within a stream for that observation.
[Replay](replay.md)

## Ordinary HTTP clients

Each preconnected client measures its first event from its own send.
The eighth-event measurements use the leader's send as the origin.
Both waves reversed the comparison order within each group. The second
wave also reversed the server startup and first measurement orders.
The client aimed to sample the leader at 20 ms, then send the follower
at 40 ms. The sample established that the first tick was in progress
at that observation only.

A64 and H64 produced identical output IDs and text. The original HTTP
records contain the planned order and aggregate work counters. Without
per-send prompt hashes they cannot independently distinguish an AH/HA
swap. The independent numerical probes checked both prompts and their
distinct KV states. Fresh HTTP clients check the fixed input manifest and
record a digest of the prompt passed to each request.

| Shared IDs | First leader | First follower | Faster follower | Eighth leader | Both eighth | Leader max gap | Either max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 (BOS) | +0.16% | −1.69% | 12/16 | −0.35% | −1.67% | −0.07% | −1.42% |
| 8 | −0.02% | −4.95% | 14/16 | +0.15% | −4.12% | +1.90% | +2.24% |
| 15 | −1.18% | −22.26% | 15/16 | +0.10% | −17.73% | +3.20% | +2.12% |
| 63 | −0.06% | −0.07% | 8/16 | +0.14% | +0.14% | +3.94% | +3.94% |
| Single | +1.05% | — | — | +1.85% | — | +1.12% | — |

| Shared IDs | Leader first (s) | Follower first (s) | Both eighth (s) |
| --- | ---: | ---: | ---: |
| 1 (BOS) | 4.039 → 4.040 | 5.285 → 5.116 | 6.106 → 6.102 |
| 8 | 4.203 → 4.134 | 5.511 → 5.147 | 6.380 → 6.018 |
| 15 | 4.033 → 4.162 | 5.231 → 4.240 | 6.088 → 5.077 |
| 63 | 2.715 → 2.590 | 2.670 → 2.548 | 3.651 → 3.517 |
| Single | 2.183 → 2.361 | — | — |

Wave 1 had 64 second sends at 40.17–49.07 ms.
Follower changes were −4.37% with 8 shared IDs
and −20.58% with 15. Peak RSS including model
loading was 1997 MiB for the reference and 1985 MiB
for the candidate.

Wave 2 had 64 second sends at 40.26–49.56 ms.
Follower changes were −6.36% with 8 shared IDs
and −22.26% with 15. Peak RSS including model
loading was 2001 MiB for the reference and 1974 MiB
for the candidate.

Within the 8-ID group the largest individual leader gap was
180.8 → 176.4 ms.
In the 15-ID group it was 171.5 → 206.6 ms.
The paired median limits do not bound an individual pause.

The two first events were closer together in all 16 comparisons at
each target prefix length. The median time between first events went
from 1,301 to 1,062 ms with 8 shared IDs and from 1,280 to 127 ms
with 15. This interval includes the stagger between the two sends.
It is a supplementary measure, separate from the follower's own wait.

In the 15-ID comparison the largest individual gap on either stream
went from 172.6 to 316.9 ms. The latter was between the follower's
seventh and eighth events, after the leader's last event. The unchanged
63-ID route on the reference server also had a 685.3 ms gap in the
second wave. Neither observation recorded a GC cycle.

The one-minute host load peaked at 10.36 and 19.52 in the two waves.
The load ceiling of 10 applied before each launch. Both runs stayed on
AC with no swapout growth and at least 51% available memory by the
recorded indicator. All observations count. The experiment did not
isolate the cause of the long pauses.

## Independent actor comparison

The single timing binary starts a fresh engine for each observation.
Both requests are staged, with the second admitted after the first
compute tick. The clock starts at actor launch after tokenization.
No logit or KV hashing occurs in the timed binary.

| Shared IDs | First leader | First follower | Faster follower | Eighth leader | Both eighth | Leader max gap | Either max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 (BOS) | +1.31% | −1.02% | 11/16 | +0.86% | −0.75% | +0.80% | +0.80% |
| 8 | −6.62% | −6.03% | 15/16 | −1.42% | −5.81% | +2.91% | +3.10% |
| 15 | −0.97% | −23.07% | 16/16 | −0.45% | −18.21% | −0.80% | −2.91% |
| 63 | +2.91% | +2.91% | 5/16 | +3.75% | +3.76% | +6.08% | +6.17% |
| Single | +2.14% | — | — | +3.36% | — | +1.48% | — |

At 8 shared IDs, the median wait between the two first events fell
from 1,127 to 901 ms. At 15 it fell from 1,161 to 122 ms. The leader
still has the same number of input rows to process up to its first
event. Variation in that interval cannot be attributed entirely to
prefix copying. The largest individual leader gap with 8 shared IDs
went from 155 to 200 ms.

On the 63-ID control the leader's time from its first to its eighth
event increased by **11.99%** and improved in only 6 of 16 pairs.
This additional interval is separate from the four event clocks and
the two maximum gaps in the frozen criteria.

The preserved actor run lasted 721.30 seconds. The host sampler recorded
UTC in whole seconds after each sample and monotonic elapsed time before
it. Their offsets from the first reading differed by up to 1.19 seconds
over the run. The [coverage record](host-coverage.json) lists all 15
offsets above 1.10 seconds. Consecutive monotonic samples were at most
3.08 seconds apart, with the two clocks' adjacent intervals differing by
at most 0.98 seconds. Each stage has an exit code of zero. Preflight
readings lack timestamps, so the exact preflight duration is unknown.

## Output and storage checks

The numerical runs used separate builds and matched all 144 complete
logit rows, final committed FP16 KV digests, positions, generated IDs,
text and stop reasons across 18 streams. A longer pair with 1,024 IDs
and a 63-ID common prefix checked correctness only. These are specific
inputs on one machine and do not establish an effect on model quality.

| IDs per input | Common IDs | Computed rows | Ticks | Peak KV (MiB) | Float scratch bytes |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 1 | 128 → 127 | 19 → 19 | 17.5 → 17.5 | 4,959,744 |
| 64 | 8 | 128 → 120 | 19 → 19 | 17.5 → 17.5 | 4,959,744 |
| 64 | 15 | 128 → 113 | 19 → 12 | 17.5 → 21 | 4,959,744 |
| 64 | 63 | 65 → 65 | 12 → 12 | 21 → 21 | 2,993,664 |
| 1,024 | 63 | 2,048 → 1,985 | 46 → 39 | 224 → 231 | 8,907,264 |

Peak KV is the high-water mark with a fresh engine. The two requests
can hold more pages at the same time when both generate together.
Physical pages remain within the original reservations of 6 and 66
pages. The float scratch high-water mark is unchanged in every group.

All predeclared conditions passed. [Decision and file digests](decision.json)
