# Two-session scheduling and projection barriers on M4

[Previous observation](../static/README.md) · [Initial design](protocol.md) ·
[Readiness check](readiness.md) · [Attention handoff](handoff.md) ·
[Direct comparison](direct.md) · [Stream check](stream.md) ·
[Activation placement](ladder.md) · [Command check](command.md) ·
[Paired streams](matched.md) · [Confirmation](confirm.md) ·
[Selected trace](trace-y.md) · [Storage control](private.md) · [HTTP](http.md)

[Compact design](compact.md) · [One-model protocol](one.md) ·
[Runtime tests](verified-compact.json) · [Reproduction](measure.md#compact-follow-up)

The [next experiment](../values/README.md) keeps the 141 dispatches
and reuses each FP16 value load across three heads. Its two new
processes, diagnostics and longer streams are reported separately.

**The compact candidate reduced paired time by 2.53% and 1.92%.**
Only the first order met the prespecified 2% minimum. Keep the
default unchanged. These are medians of 24 paired times for seven
dual forwards per order. Both single controls changed by less
than 0.7% in either run.

With four workers, combining the two-row QKV and Gate/Up projections
removes 84 of 225 dispatches per dual forward. Each worker also
applies SwiGLU to the Gate and Up ranges it just computed. N is
the [standalone patch](#reproduce) with the original 120-byte executor.
Its worker loop, completion channels and KV memory are unchanged.
Both earlier prototypes P and S failed the descriptor size test.

- [Compact implementation and measurements](#compact-grouped-projections)
- [Compact replay results](#seven-forwards-from-a-fixed-parent)
- [Compact trace and job timings](#waking-running-and-joining-on-the-compact-build)
- [64-token Go streams with N](#longer-requests-on-one-engine)
- [Worker wakes and owner waits](#which-wait-is-being-measured)
- [Separating QKV, Gate/Up and SwiGLU](#which-barrier-matters)
- [Independent comparisons](#independent-s-binaries)
- [Eight-token client comparison](#paired-client-launches-with-the-same-actor)
- [64-token HTTP comparison](#longer-requests-over-loopback)
- [Export and reproduction](#reproduce)

The earlier F/Z comparison left a +4.35% two-session difference.
Both run their ordinary attention path in that cell. A change in
process CPU time cannot identify when a runnable goroutine waited
to execute or when the caller woke up to collect a result. The new
observations isolate those mechanisms. They cannot reconstruct
scheduling during the old run.

All changes live in this validation directory. The reference Z is
the direct, zero-extra-KV-backing build from the previous comparison.
It includes the earlier optimization for one session. It differs from
the main revision. This study uses Llama 3.2 3B Q4-mixed, FP16 KV,
four Go Ps, four fixed workers and Go 1.27.1 on Apple M4 with AC
power. Each fixed-parent replay takes seven consecutive greedy steps
from the same immutable prefix. A dual step generates one token for
each of two sessions. The two controls use one session at 128 and
1,024 tokens. Dual uses 1,024 tokens per session.

## What changes

| Policy | Parallel groups in each layer | Completion | Groups per dual forward |
| --- | --- | --- | ---: |
| Z | Q, K, V, attention, O, Gate, Up, Down | Channel | 225 |
| W | As Z | Last worker | 225 |
| P | QKV, attention, O, Gate/Up, Down | Channel | 141 |
| C | As P | Last worker | 141 |
| D | QKV through attention, O, Gate/Up, Down | Channel | 113 |
| E | As D | Last worker | 113 |
| Q | QKV, attention, O, Gate, Up, Down | Channel | 169 |
| S | As P with [worker activation](activate.go.txt) | Channel | 141 |
| N | S using the [existing callbacks](compact.go.txt) | Channel | 141 |

A group sends four jobs. There are 28 layers and one final vocabulary
projection. The original buffered completion channel can unblock the
owner for each worker. W, C and E add all jobs to a reusable Go
`sync.WaitGroup` before dispatch. Completion follows the end of each
borrow, with a separate wait group retained for shutdown. No polling
or core pinning. [P and C](projections.go.txt) concatenate the same
per-lane output tiles across independent matrices. Even the two Gate
and Up range scans remain separate.

[D and E](handoff.go.txt) let each lane consume six query heads and
two KV heads from each session immediately after its QKV work. The
lane visits the sessions in turn, reuses three score vectors, and
borrows 4,096 of the 16,384 unused Gate elements to stage the two
FP16 key/value rows collectively across all four lanes. The owner
commits valid rows in their original order after the join. The
independent single-row path remains available in all nine builds.
The eligibility guards and expected bypasses are in the
[design](protocol.md) and [boundary checks](verify.py).

## Compact grouped projections

The initial P and S designs added a workspace pointer. The Go
allocator still used 128 bytes, but the *type* grew from 120 to
128 bytes. Both patches failed the existing
`TestProjectionDescriptorFootprint`. Those builds remain here as
experiments only. All references to P and S below describe the
original binaries, including failed checks. N is a separate build.

N [reuses the two cached callbacks](compact.go.txt) already used
by single-row projections. The grouped callbacks check the current
normalized input length, never the capacity left by a previous
batch. The caller first checks the model shape, context length,
native kernels, projection weights and inputs. It lends the current
block to the workers only until they have joined. Each lane keeps
both Up rows and writes the activated values back into its own
Gate tiles. Down starts after all four jobs return. No additional
model, KV buffer, worker, spin loop or per-job allocation.

The [regression test](compact_test.go.txt) starts from the single
Qwen QKV and Llama Gate/Up calls, switches to paired Llama calls
with changed weights and back to single, on the same backing
arrays. It checks every output bit and descriptor release.
[Shape checks](verified-compact.json) matched Z across six single
and eight additional cases. The executor and workspace retained
Z's type sizes (120 and 18,848 bytes) and heap classes (128 and
19,072 bytes). [Isolating the callbacks](callbacks.json) with
[a temporary test overlay](cold.py) showed one 16-byte allocation
for each newly initialized slot, 32 bytes for both together, and
zero on reuse across all three sweeps. Those are once per workspace
and exclude the buffers, workers and model.

The [binary comparison](layout.json) also matters for the single
control. Ten of twelve inspected functions had identical instruction
mnemonic sequences, including the worker loop, dispatcher and
single-row attention. The shared Gate/Up callback grew from 336 to
608 bytes. The parent prefill function grew from 10,752 to 11,424
bytes. Matching mnemonics alone do not prove equal timings.

The first N export passed the inference tests, then failed the
existing staged context-sweep build. Its Python tool expected three
consecutive compact projections, a separate attention call and the
old Gate/Up method name. The N export includes a [probe-only
fix](probe.patch.txt). For a fused single row, the probe records
one joint interval and suppresses attention-only ratios when arms
do different work. For a paired Gate/Up call, the projection span
includes the worker activation. All eight isolated probes built.
[Native-shape checks](stagecheck.json) verified the logical counts
and final logits and new KV digests with and without shared KV.
The ordinary N command was byte-identical across the probe fix.

### One model, two compiled entry points

The [first ZN start](admission/result.json) stopped during the
first model load. System swap-outs rose by 70,824 pages before
N had loaded or any parent had been restored. No speed observation
came from that process. The [stricter admission check](admission.md)
also requires at least 60% reported free memory throughout the
30-second hold before the first load.

The [second attempt](second-admission/result.json) passed that
check and stopped during the second load. The system swap-out
count rose by 272,952 pages. Neither observation includes any
replays. The counters cannot assign the swap activity to a process.

The [new comparison](one.md) uses one resident per process. Both policies
share the same private weights, four worker goroutines, KV parents
and workspace. [The test harness](shared.py) adds the original Z
methods to the N test package. The harness selects the full forward
method outside the clock and calls both through the same indirect
call site. It saves each policy's two callbacks separately and
clears both sets on loading a new parent. [The switch test](switch.json)
compares all seven steps, final KV and unchanged parents in ZNNZ
order on a synthetic fixture. The extra method slots belong only
to the comparison harness.

Each ordinary process ran 114 replays including six readiness
replays. ZN and NZ denote opposite execution orders in the first
dual pair. Each process runs **both** orders. The second process
reverses all mixed pairs and retains the controls. This isolates
the change in dispatch with one model. It does not measure the effect
of loading two separate commands in a different order.

The first [one-model preflight](one-preflight/result.json) expired
after 360 host checks. Free disk peaked at 3,332 MiB, below the
4 GiB minimum. That window contained no model load or timing.
Its 147,375 additional system swap-outs were observed before
any resident started.

After a host restart we collected four full runs on AC power.
The [ordinary crossover](one/result.json) used one process per
order. The [Go trace](one/trace/result.json) and [job
clocks](one/clocks/result.json) each used a separate fresh process.
All four held one copy of the model. There were no system swap-outs
in these runs. The earlier, interrupted attempts are separate.

### Seven forwards from a fixed parent

| First mixed pair | Dual time | Wins / 24 | CPU | Typical step | Paired max | 128 single | 1,024 single | Checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Z then N | −2.53% | 24 | −0.16% | −2.47% | −3.36% | +0.07% | −0.28% | 11/11 |
| N then Z | −1.92% | 19 | +0.33% | −2.05% | −1.62% | +0.04% | −0.63% | 10/11 |

All changes are medians of N/Z ratios within the mixed pairs.
Typical step and paired max compare the median and maximum of
each group of seven. There were eight pairs per single control in
each run. Timed I/O and readiness checks passed. In both runs
all 168 dual steps on each side exceeded 100 ms. That count
could not distinguish the policies here.

| First mixed pair | Z total | N total | Z p95 | N p95 | Z worst | N worst |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Z then N | 18.554 s | 17.813 s | 118.28 ms | 112.09 ms | 152.05 ms | 134.49 ms |
| N then Z | 19.275 s | 18.849 s | 149.17 ms | 142.23 ms | 187.92 ms | 146.39 ms |

Summing the 24 mixed dual observations per arm gives reductions
of 3.99% and 2.21%. The [decision](direct.md) uses paired medians,
so the **second order missed the required reduction**. In the
[per-position analysis](one/impact.json) the first step fell by
2.85% and 2.21%, the next six taken together by 2.69% and 1.87%.
Omitting each pair in turn gives reductions of 2.50–2.56% and
1.85–1.99% respectively. Even the latter range's upper end
(1.9925%) misses the cutoff. The reported decision keeps all pairs.
The [sensitivity calculation](impact.py) uses the same exact
integer ratios through the median as the original scorers.

In both runs and both arms the median allocation per seven
dual forwards was 7,342,048 bytes. Retained capacity was 1,288,304
bytes of float workspace and 242,221,056 bytes of KV pages. These are
separate from the allocation totals and from process RSS.

Single-session medians passed both guards. Single maxima rose
in all four comparisons. At 1,024 tokens they moved from 90.14
to 90.89 ms and 98.70 to 104.26 ms, with one N step above 100 ms.
The corresponding p95s fell from 89.01 to 86.30 ms and 89.50 to
87.98 ms. At 128 tokens maxima rose from 93.60 to 99.38 ms and
81.86 to 84.07 ms. With only 56 mixed single steps per arm in
each cell, this leaves single-session tail risk open.

### Waking, running and joining on the compact build

The [execution trace](one/trace/result.json) covers four mixed
pairs per cell, 28 timed forwards per arm. The [event
reduction](paired_trace.py) tracks runnable intervals on the Go
scheduler and checks them against an independent reconstruction.

| Sessions | Arm | Groups | Worker wakes | Owner wakes | Worker p50 | Worker p95 | Wake union | Owner ready |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | Z | 225 | 900.00 | 873.14 | 6.08 µs | 22.66 µs | 4.510 ms | 0.930 ms |
| 2 | N | 141 | 563.96 | 546.86 | 7.17 µs | 23.87 µs | 3.191 ms | 0.585 ms |
| 1 | Z | 113 | 451.93 | 419.96 | 7.30 µs | 22.53 µs | 2.290 ms | 0.392 ms |
| 1 | N | 113 | 452.00 | 425.36 | 7.04 µs | 23.68 µs | 2.394 ms | 0.419 ms |

Worker and owner counts are per-forward means. Worker percentiles
are per notification that made a parked worker runnable. The wake
union is the median time per forward with at least one such worker
waiting to run inside the 28 layers, excluding the vocabulary
projection. The owner column is the mean time per forward spent
runnable after completion notifications, including that projection.

The dual path made fewer workers runnable. The median time to
resume after one wake **increased**. Shares of total wake delay
ranged from 24.69% to 25.63% in Z and 24.70% to 25.20% in N.
These are goroutine identities. They do not identify individual
hardware cores. In the layers the median interval with the caller
blocked, a pending worker wake and no worker running fell from
17.89 to 11.14 µs. Most wakes overlapped another worker running.
A delayed worker can still determine when the group finishes.
The mean time with the owner blocked (141.51 and 137.71 ms)
includes the workers' computation. Do not count it as avoidable
scheduler delay or add overlapping intervals together.

In the separate [job-clock build](one/clocks/result.json) we
followed each group's last-finishing callback. These are medians
of per-forward sums over the full set of groups, in milliseconds.
A send timestamp is taken just before sending the job. The time
until entry includes channel operations and scheduling.

| Sessions | Arm | Send to entry | Callback body | End to join | Before Down |
| ---: | --- | ---: | ---: | ---: | ---: |
| 2 | Z | 3.393 | 99.571 | 0.263 | 1.982 |
| 2 | N | 2.001 | 99.091 | 0.162 | 0.198 |
| 1 | Z | 1.606 | 77.300 | 0.140 | 1.026 |
| 1 | N | 1.611 | 77.516 | 0.139 | 1.028 |

The last column is the interval from the preceding projection
group's join until the Down dispatch. N puts the dual activation
inside that preceding group. The median time including both
groups and their gap changed from 54.252 to 52.615 ms. The clocks
and the trace describe different executions. None of their times
enter the ordinary speed comparison.

### When fewer workers run

[This reduction](occupancy.py) uses disjoint intervals from the
[existing traces](one/occupancy.json). While the caller is blocked
on completions within a layer, first assign any interval with one
or more workers waiting to run after a job notification to a
single wake bucket. Split it by whether any other worker is running.
For the remaining intervals count running worker goroutines from
zero through four. Keep time when the owner is runnable after a
join, the rest of the layers and time outside the layers separate.
The parts sum to the full wall duration for every forward. A Go
goroutine in the running state can still be delayed by the OS.

Compare the means of the slowest and fastest seven forwards out
of 28 for each build on its own. In the earlier K trace of S the
slow group took 11.379 ms longer. Of that difference, 6.500 ms
fell in intervals with one to three workers running and no pending
job wake, 1.668 ms in wakes that overlapped another worker running,
and 0.074 ms in the owner's post-join runnable state. This is a
description of the slow steps within S. K also contains severe
stalls in other arms. Its Z slow group averaged 404.54 ms per
forward with 1.67 CPU seconds per second of wall time. Compare
ordinary speed only with the uninstrumented pairs.

The [job reduction](occupancy.py) uses a separate build. For each
step, sum the callback duration of the last finisher in each group.
Compare it with the sum of the mean duration of that group's four
jobs. The last finisher can start late and have a shorter body
than another worker. This difference is descriptive and cannot
be claimed as time a scheduler could save.

In the 56 X steps for S, the 14 slowest versus the 14 fastest
showed a 52.481 ms increase in the last finisher's callback time,
compared with 19.322 ms in the four-job mean. Gate/Up contributed
18.387 ms and attention 13.820 ms to the first number. The same
calculation on Z gave 53.568 ms and 19.937 ms overall. These are
independent groups of observations from the trace above.

In the new [N trace](one/occupancy.json), the difference between
slow and fast quarters was 5.035 ms for a dual step. The owner
waited 4.194 ms longer with one to three workers running and no
pending job wake. Wake intervals that overlapped another worker
running grew by 0.247 ms. The owner's time runnable after a join
grew by 0.024 ms. The corresponding Z numbers were 7.971, 6.249,
1.181 and 0.025 ms.

The independent N job clocks showed a 3.714 ms difference in
wall time. The last finisher's callback body grew by 3.847 ms,
while its send-to-entry time fell by 0.178 ms. The mean over
four jobs grew by 1.372 ms. Attention contributed 1.430 ms to
the last finisher increase, followed by Gate/Up at 0.793 ms.
This points to differences in elapsed work within groups as a
target for further investigation. A callback can be descheduled
or stalled. The observations cannot separate those effects from
the time spent executing instructions.

### Longer requests on one engine

We next measured [64-token Go streams](long.md) on Z and N. Both
used one loaded engine and the same prefix. On each launch the
clients used a common start signal. We timed until all consumers
finished and the engine released every request. A separate [local command
check](cli-n/result.json) used a fresh process.

All 76 streams in [46 launches](long/result.json) produced the
expected token and text digests. The first eight token digests
also matched the shorter runs. There were 4,864 generated tokens
after prefix priming. We kept both warmups, all mixed
comparisons and both same-arm control pairs.

| Sessions | Pairs | Release | Wins | First token | Eighth token | Tokens 9–64 | CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 8 | −0.24% | 5 | +2.28% | +1.98% | −0.55% | −0.43% |
| 2 | 12 | −2.35% | 12 | −3.43% | −2.54% | −2.36% | −0.20% |

These are medians of paired N/Z changes. Arrival times use the
later client at each token. The last interval starts when
every client has token eight and ends when all have token 64. CPU covers the process.

The dual release time decreased in all 12 pairs. It fell by
4.83% and 1.37% in the two passes, and by 2.03% and 2.35% with
N first and second. Consecutive runs of the same policy changed
by −0.39% for N and +1.13% for Z. The dual median of per-pair
maximum gap changes was −4.13% with eight wins. For the single
control the maximum gap change was +1.08% with four wins. The
first and eighth single arrivals also took longer.

| Sessions | Arm | Total through release | Paired ticks | Gap p50 | Gap p95 | Gap max |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Z | 63.537 s | 0 | 118.75 | 160.91 | 200.72 |
| 1 | N | 61.830 s | 0 | 108.13 | 158.91 | 170.38 |
| 2 | Z | 117.120 s | 768 | 141.89 | 223.74 | 271.31 |
| 2 | N | 111.232 s | 768 | 139.90 | 168.49 | 185.79 |

The second table pools all token gaps within each mixed arm,
in milliseconds. The largest pooled gap can reflect just one
outlier. Dual time summed across pairs fell by 5.03%. The two
arms each served both clients in all 768 mixed dual ticks.
Including warmups and same-arm controls, 1,920 ticks served two
clients and 1,024 served one. No I/O events were recorded during
launches. Both arms peaked at 8,907,776 bytes of float workspace
and 234,881,024 bytes of KV, including 117,440,512 bytes of
cached prefix. These are the stream engine's capacity counters.
The observation supports a sustained benefit for this one engine.
It does not change the fixed-parent decision.

On the separately exported N command, two loopback clients also
matched the expected eight-token sequences. They reused 2,046
prefix tokens in total, shared all eight ticks, and released all
admission and KV reservations. An earlier startup stopped on a
power change before any requests. No timing comparison uses
that functional check.

## Which wait is being measured?

1. [Go execution trace](scheduler.py) counts worker goroutines
   actually parked on a channel and made runnable by the dispatcher.
   It measures runnable to running. A different series measures when
   a worker unblocks the owner, separating waiting from runnable
   time. Owner waiting includes useful computation. Preemptions have
   their own series. A Go P is a runtime execution resource. Its
   identity does not tell us which physical core ran a goroutine.
2. [Job timestamps](clock.go.txt) start just before sending each
   job and enclose its callback. For the last callback to finish,
   split the group's wall time into the offset before its send,
   send to entry, callback duration and finish to owner join.
   These four parts add to the group span. They include any
   scheduling, memory or computation in those intervals. Summing
   the lags of *all* four workers would count overlapping time.
3. [Ordinary replay](observe.py) uses no job or dispatch clocks
   and no trace. The selector is set before replay. Only these
   replays rank the four policies within a screen. Direct binaries
   remove the selector too. Timed durations exclude hashing, cache
   forking, prompt processing and model load.

[The initial experiments](exploration.md) show why a smaller
number of wake-ups alone is insufficient. In the first trace a
WaitGroup cut mean owner wakes from 874.7 to 225 per dual forward,
but the independently clocked median finish-to-join time grew
from 0.307 to 0.341 ms. The two ordinary comparisons of the same
change after grouping projections moved by −0.15% and +0.14%.
The QKV-to-attention handoff was sensitive to background load.
All three initial screens failed their controls. The record
includes [the interrupted attempt](interrupted/result.json)
and the [separate stream consumers](exploration.md#actual-stream-consumers).

## Which barrier matters?

The [placement experiment](ladder.md) separates three changes.
Q combines only QKV. P also groups Gate and Up. S moves the
element-wise SwiGLU into the worker that just computed the
corresponding Gate and Up ranges. S still writes Up and uses the
same division, conversion to float32 and multiplication. Down starts
only after all four workers have finished.

In [X](X/result.json), subtract adjacent dispatch timestamps
after the forward, with no new clock reads in the job loop.
These are medians in milliseconds over 56 dual forwards per
policy, summed over 28 layers within a forward. Gate to Down
includes both end groups. The last two columns cover send to entry
and finish to join on the last-finishing path over *all* dispatches.

| Policy | Groups | Gate and Up | Gap before Down | Down | Gate to Down | Entry lag | Join |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Z | 225 | 37.743 | 2.109 | 20.839 | 60.819 | 2.769 | 0.269 |
| Q | 169 | 39.542 | 2.098 | 21.438 | 63.044 | 2.341 | 0.210 |
| P | 141 | 38.896 | 2.137 | 21.351 | 62.354 | 1.865 | 0.181 |
| S | 141 | 37.471 | 0.192 | 20.558 | 58.231 | 1.579 | 0.176 |

The median gap fell by 1.945 ms with the same dispatch count.
The gap includes activation, dispatch preparation and any
descheduling. Some work moved inside the preceding group. On
the 1,024-token single control, P and S measured 1.079 and
1.081 ms respectively. The variation in the callback spans
is large relative to the gap. These clocks alone cannot decide
whether elapsed time improved.

The [Y ordinary comparison](Y/result.json) used the same 12
readiness and 200 scheduled replays as [H](exploration.md#ordinary-replay).
The 24 dual quartets cover all permutations, split into two passes.
Each single has eight quartets. The dual maximum compares the worst
step within each seven-forward replay. No major faults or block
inputs in either phase. The one-minute load ranged from 3.79 to 6.88.
Each line is a separate set of paired ratios of seven-step sums.
The combined ratio is not the product of the component medians.

| Pair | Dual elapsed | Wins | Pass one | Pass two | Dual CPU | Dual maximum | Single 128 | Single 1,024 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Q/Z | −0.35% | 13 | −0.01% | −0.57% | +0.24% | +0.01% | +0.47% | +0.50% |
| P/Q | +0.02% | 12 | −0.26% | +1.90% | +0.09% | +0.60% | −0.04% | −0.54% |
| S/P | −1.06% | 17 | −0.43% | −2.38% | +0.34% | −0.74% | −0.94% | +0.67% |
| P/Z | −0.48% | 14 | −0.67% | +0.72% | +0.18% | −0.29% | −0.08% | −0.43% |
| S/Z | −1.47% | 16 | −1.55% | −1.42% | +0.62% | −1.25% | −0.99% | +0.58% |

**S qualified for independent confirmation.** Its elapsed ratios
were lower than Z's when S ran earlier (−1.42%) or later (−1.68%).
S also led P in both orders. The median of all 168 dual steps
went from 111.00 to 109.93 ms and p95 from 174.77 to 168.61 ms.
The worst step grew from 190.11 to 220.46 ms.

The total of those steps went the other way. S took 21.257 seconds
and Z took 20.704. The 16 wins saved 489 ms and the eight losses
cost 1,043 ms. In both passes the largest excess was in quartet 12.
It was 386 ms in the first and 282 ms in the second, with different
arm orders. Process CPU divided by elapsed fell from 3.74 to 3.05
and from 3.66 to 3.03 in those pairs. This does not identify a
cause. All observations, including these two, count in every metric.
Neither a positive screen nor a lower median guarantees more
tokens over the full duration.

### Wake-ups in the placement experiment

[K](K/result.json) traces the identical Y executable. Worker and
owner counts are means per measured dual forward. Worker delays
pool actual channel wake-ups. Owner runnable time sums within
each forward and then averages over the 28 measured forwards.
These are independent of the job clocks in X.

| Policy | Worker wakes | Worker median µs | Worker p95 µs | Owner wakes | Owner runnable ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Z | 899.89 | 8.640 | 628.480 | 872.71 | 1.199 |
| Q | 675.93 | 6.464 | 17.408 | 646.11 | 0.487 |
| P | 564.00 | 8.960 | 23.872 | 537.89 | 0.479 |
| S | 563.96 | 6.400 | 17.536 | 534.14 | 0.422 |

The lower number of dispatches is deterministic. The delay of
each wake is highly variable. In a [post hoc split](tails.json)
by wall time within each arm and collection, Z's fastest and
slowest seven steps in K averaged 101.03 and 404.54 ms. Summed
worker channel wake delays went from 7.42 to 341.37 ms, with
overlap. The owner's runnable interval went from 0.65 to 2.87 ms.
The trace includes an extreme episode. It cannot establish that
a given policy prevents those delays.

In X the slowest 14 S steps averaged 55.70 ms longer than its
fastest 14. The last callback paths accounted for 52.48 ms
of the difference inside callback bodies and 3.23 ms between
send and entry. Finish to join was 0.180 and 0.178 ms in the
two groups. Process CPU per unit of elapsed time fell from
3.68 to 2.92. Z also spent 53.57 ms more inside callback bodies
in its slower quarter. The [calculation](tails.py) preserves
all steps. A callback can be descheduled or waiting on memory.
Elapsed callback time alone cannot distinguish either from
computation. Targeting only the final join has limited scope
in these samples.

### When wake-ups overlap

A second [offline pass](overlap.py) uses the **same three traces**
and checks that it reproduces all the original wake, join and
preemption records exactly. It integrates time between transitions
inside each of the 28 existing layer regions. This excludes the
final vocabulary projection. At every instant, it tracks the four
workers, the owner and all four Go Ps. The [archive](overlap/result.json)
contains means and medians across the same measured dual forwards.
Here are medians, in ms per forward, over 28 observations per row.

| Trace | Arm | Wake sum | Wake union | During owner wait | Also an idle P | No worker running |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| R | Z | 10.369 | 5.058 | 4.691 | 4.559 | 0.023 |
| R | P | 5.148 | 2.823 | 2.657 | 2.477 | 0.012 |
| V | Z | 6.770 | 3.612 | 3.413 | 3.218 | 0.017 |
| V | P | 4.387 | 2.285 | 2.142 | 2.077 | 0.011 |
| K | Z | 7.258 | 3.702 | 3.521 | 3.428 | 0.017 |
| K | S | 4.646 | 2.360 | 2.224 | 2.173 | 0.011 |

Wake sum counts each worker's delay from being runnable after a
job notification until executing. Union counts overlapping delays
once. The next column intersects that union with the owner blocked
on a completion. The last two columns further restrict the same
intersection independently, first to an idle P and then to zero
workers in Go's running state.

In K the owner was waiting with at least one worker ready after a
channel wake for a **mean** 44.98 ms in Z and 2.64 ms in S. The
large Z mean includes the slowdown seen above. Across these
intervals at least one other worker was in Go's running state
99.94% and 99.58% of the time. At least one P was idle 99.68%
and 97.14% of the time. These observations can coexist. Running
in a Go trace does not guarantee instruction retirement, and an
idle P says nothing about a specific core being available. A late
worker can still make an entire group finish later. Neither this
intersection nor its complement measures recoverable latency.

### When did the resuming P become active?

For each layer wake in K, identify the Go P where the worker
eventually resumed. Sometimes this P was idle when the dispatcher
made the worker runnable. For just these observations, split
the wait at that P's **first** idle-to-running transition after
the notification. These are arithmetic means per wake in µs.
A P can go idle again before this worker runs.

| Arm | Layer wakes | Resumed on a P initially idle | Until activation | Activation to resume |
| --- | ---: | ---: | ---: | ---: |
| Z | 25,085 | 17,365 | 67.397 | 20.583 |
| Q | 18,814 | 13,823 | 10.102 | 0.878 |
| P | 15,680 | 11,524 | 18.785 | 3.798 |
| S | 15,679 | 11,483 | 10.711 | 1.268 |

In S, the first interval accounted for 89.41% of summed runnable
time in this subset. This describes where the observed wait falls
in time. The eventual P is known only at resume. The worker could
have run elsewhere and there is no evidence that activating that
P was the sole reason for the delay. The slow episode strongly
affects Z's means.

An early reduction of overlaps cleared the current interval
when a Go trace generation restated a goroutine's existing state.
Keeping that state changed 55, 41 and 35 forwards in R, V and K
respectively, including warmups and single controls. For example
the median Z union in K changed from 3.686 to 3.702 ms. A
[regression test](../../../../../test_dual_waits.py) covers
restated waiting and runnable states. The corrected intervals
agree with the original ordered wake and completion records up
to the final head in all 840 forwards. No timings were recollected.

## Independent S binaries

[The mapped comparison](confirm/result.json) used a read-only
mapping for the same 1,344 MiB as the earlier direct comparison.
S won 22 of 24 pairs. The elapsed reduction was **1.9957%**,
below the required 2% using the full precision. It was 2.10%
and 1.71% by pass, and 1.85% and 2.00% by relative order.
Paired CPU rose 0.12%, the typical step fell 2.08% and the
paired maximum fell 1.80%. Single elapsed rose 0.24% for the
short control and 0.55% at 1,024.

Across the 168 measured dual steps per arm, pooled median went
from 108.87 to 106.84 ms, p95 from 115.77 to 131.10 and worst
from 126.94 to 183.65. The two losing pairs cost 395 ms together.
The 22 wins saved 384 ms. This left the totals almost unchanged,
18.187 and 18.197 seconds. Neither arm incurred major faults or
block input on the 108 scheduled replays. Z had nine major faults
during the six readiness calls. Both the elapsed and readiness
rules failed. The [symbol comparison](confirm/layout.json)
also shows the shared prefill entry grew to 11,424 bytes.

### Ordinary model storage in both load orders

[The storage control](private.md) builds the same production
code with the fixture's shared mapping disabled. Each process
keeps a private model on the Go heap as in the actual server.
Two processes are needed only for the comparison. The
[results](private/result.json) use the identical confirmation
schedule and limits in each load order. The order of calls
stayed the same. Each row has 24 dual pairs and eight pairs
per single control.

| Loaded first | Dual elapsed | Wins | Dual CPU | Dual maximum | Single 128 | Single 1,024 | All dual steps | Decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Z | −2.32% | 21 | +0.10% | −2.41% | +0.24% | −0.63% | −3.09% | Pass |
| S | −2.05% | 22 | +0.27% | −2.23% | +0.30% | +0.28% | −4.08% | I/O |

For Z first, p95 fell from 128.92 to 114.44 ms, while the
absolute worst grew from 152.82 to 159.34 ms. For S first, p95
fell from 299.62 to 294.14 ms and the absolute worst from
343.03 to 323.47 ms. One-minute load ranged from 3.35 to 3.84
and 5.02 to 8.18 respectively. Only the preflight imposes a
load limit. No replays were removed or repeated.

Both orders met the timing limits, including both passes and
both relative orders, with no block input. When S loaded first,
Z recorded nine major faults in readiness. Each arm had one
additional major fault in the scheduled replays. Z's was at
single 1,024 and S's was at dual, both in the first pass.
**The joint storage criterion failed.** The measurements support
a small reduction in typical latency in the tested setup.
They give no guarantee about the slowest step or the source
of any fault.

## Paired client launches with the same actor

[One engine](matched.md) kept the same four workers, model, prefix
and workspace for 160 launches. After all requests released, the
driver published the next policy. The actor applied it before each
forward. The build checks that removing the test hook restores
the byte-identical Y decoder source. No clocks inside the worker
or projection code. It took one fixed arm per launch. The launches
include 16 warmups and eight same-arm dual pairs.

All [280 completions](L/result.json) matched the earlier stream
digests. All 120 two-client launches finished in eight ticks each,
so all 960 ticks served both clients. No major faults, block input
or swap growth. The KV and workspace capacities matched the earlier
study, including the smaller capacity before the first dual launch.
The arm ratios below compare within a quartet. First measures time
until both streams have produced an event. Gap and maximum use
all 14 intervals between tokens in each launch. Release includes
both clients waiting for completion and release.

| Pair | Dual release | Wins | First | Gap | Maximum gap | Dual CPU | Single release |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Q/Z | +0.13% | 11 | −1.25% | −0.30% | +3.74% | −0.06% | −0.04% |
| P/Q | −0.31% | 14 | −0.09% | −0.46% | −0.08% | −0.12% | +0.34% |
| P/Z | −0.95% | 21 | −1.13% | −0.81% | −0.70% | −0.05% | +0.91% |
| S/P | −1.08% | 20 | −1.56% | −1.00% | −0.78% | +0.53% | −0.26% |
| S/Z | −1.98% | 20 | −2.72% | −1.85% | −1.86% | +0.25% | +0.12% |

Z and S had median dual release times of 902.60 and 883.47 ms.
The S/Z paired savings were 1.98% and 2.05% by pass, and 2.08%
and 1.95% when earlier or later. Total dual release time over
24 launches was 21.896 and 21.591 seconds, a 1.39% reduction.
Pooled p95 token gaps rose from 125.39 to 130.04 ms despite
the improvement in most paired maximum gaps. The single release
comparison changed direction between passes and S won four of
eight. The repeated-arm release changes ranged from −1.8% to
+42.2%. Retain the tails and distinguish this short, primed
workload from full-prompt latency, independent executables
and the fixed-parent screen.

## Longer requests over loopback

The [HTTP protocol](http.md) uses the ordinary Z and S commands
in separate processes on the same Mac. Each keeps its own model.
The client starts with connected sockets and measures through the
last HTTP response, including client scheduling and transport.
After priming each server, all requests reuse a 1,023-token prefix.
A warm launch requests eight tokens from each of A and B on each
server. The following requests ask for 64 tokens.

Across [46 launches](sustained/result.json), all 76 streams
finished and released, generating 4,640 tokens. A matched the
saved 64-token CLI IDs and text. B repeated across both arms
and orders. Both matched the original eight-token prefixes. At
each check both admission slots were free and no KV reservations
were held. The two one-token priming requests are separate.

| Clients | Pair count | First | Eighth | Remaining 56 | Last EOF | Wins | Pass one | Pass two |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 8 | −1.76% | −2.34% | −5.34% | −6.63% | 7 | −8.99% | −3.84% |
| 2 | 12 | −4.10% | −5.69% | −2.44% | −4.60% | 9 | −0.88% | −13.44% |

Each percentage is the median of S/Z paired duration ratios,
expressed as a change. First and eighth end when every client
has received that token. Remaining measures the time from the
eighth to the last token on the same basis. Wins and passes
refer to the last EOF. For two clients the median last EOF
change was −2.16% with S first and −5.77% with S second.
All twelve S launches reached the eighth event sooner. The
paired median change in the typical gap was −1.86%.

| Clients | Arm | Tokens | Both active / ticks | Median last EOF, s | Total, s | Aggregate tok/s | Gap p95, ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Z | 512 | 0 / 512 | 8.101 | 64.249 | 7.97 | 158.38 |
| 1 | S | 512 | 0 / 512 | 7.736 | 59.514 | 8.60 | 128.38 |
| 2 | Z | 1,536 | 767 / 769 | 10.649 | 119.689 | 12.83 | 191.00 |
| 2 | S | 1,536 | 768 / 768 | 9.651 | 109.116 | 14.08 | 172.17 |

Totals use the mixed launches only. Rate divides token count
by total time to the last EOF. Gap p95 pools individual token
intervals. Different statistics need not give the same ratio.

[Client timing](sustained/clients.json) showed one partial
overlap in 30 two-client launches including warmups and controls.
In the second pair of pass two, Z's first token arrivals were
179.59 ms apart. The 128 output tokens
took 65 engine ticks with 63 shared, compared to 64 shared ticks
on S. Request acceptance times were unobserved. That pair stayed
in all results. Over the mixed launches the median first-token
arrival skew was 0.455 ms for Z and 0.474 ms for S. Across all
dual launches 1,807 of 1,809 ticks served both clients.

As a [sensitivity check](clients.py), omitting each mixed dual
pair in turn gives a median EOF reduction ranging from 4.01%
to 5.20%. The paired result therefore survives any one such
omission. It remains sensitive to the period of observation.
Even with the same executable twice, Z took 19.41% longer on
its second call and S took 1.72% less. The single-session
result also moved substantially despite bypassing the dual
code. One-minute load ranged from 4.56 to 9.24 at launch
checks. Treat these rates as observations on this host. The
experiment cannot isolate a 4.60% implementation speedup.

Peak process RSS was 2.145 GiB for Z and 2.127 GiB for S,
including load and prefill. Both retained at most 224 MiB
of KV pages including the 112 MiB prefix cache. Both reached
8,907,776 bytes of float arrays. The increase of 512 bytes
from the eight-token case matches one extra 32-position
score stride for each of four worker lanes at four bytes per
element. No additional KV backing. AC stayed connected and
the system swap-out counter did not grow.

## Memory, correctness and scope

[Go object probes](verified.json) and [the handoff probes](verified-handoff.json)
apply the exported patch to the pinned main revision. [The placement probes](verified-ladder.json) cover Q and S.
Across all nine builds, `decodeWorkspace` is 18,848 bytes in the type system and
costs 19,072 heap bytes as an empty escaping object. The empty
executor costs 128 heap bytes in Z, P, D, Q, S and N, 144 in W, and 160 in
C and E. P and S borrow one extra pointer, increasing the executor
struct from 120 to 128 bytes within the same heap size class.
These numbers exclude channels, goroutine stacks, referenced
buffers and the model. The same 4,096 Gate slots in D and E are
overwritten by the next FFN. They introduce no additional retained
KV backing.

| Fixed case | Float backing in bytes | KV page bytes after seven steps |
| --- | ---: | ---: |
| Single 128 | 638,464 | 18,350,080 |
| Single 1,024 | 652,400 | 121,110,528 |
| Dual 1,024 | 1,288,304 | 242,221,056 |

In both private load orders, the median allocation over one
seven-forward dual replay was 7,342,048 bytes for both Z and S.
This includes ordinary page growth and is separate from retained
capacity and process RSS.

Capacities reflect this exact sequence of loads. In the first
synthetic reuse check we mistakenly compared capacity before and
after a longer context. It grew from 1,288,192 to 1,304,576 bytes
even in Z. The corrected test checks output and KV identity on
reuse and matches every capacity to Z at the same point in the
sequence. It also checks the previous six single cases and eight
additional cases including staggered lengths, two workers, and
switching between one and two sessions. Cancellation occurs after
the first layer and again before commit, followed by a retry.
The direct regression tests exercise both planes, row-major error
selection, repeated callbacks and zero allocations in a warmed
handoff. Temporary counters are confined to route tests. The later
[platform-specific test guard](platform.json) limits the native
two-row projection test to Darwin arm64. Rerunning P and C changed
only their route test executable hashes, with identical runtime
sources, allocation classes, signatures, capacities and routes.

The complete fixed-parent studies here contain 1,930 replays
(13,510 forwards). These include the two original trace checks,
readiness, warmups and same-arm controls. All matched the expected
token IDs, full-logit digests, positions and KV bytes and hashes.
The 90 replays before the system swap stop are separate. Fixed
replay journals retain the same short ID sequences as the original
fixtures. The CLI and live stream checks retain only digests of
completion content.

The clean commands for [P](cli/result.json), [S](cli-s/result.json)
and [N](cli-n/result.json)
each produced the byte-identical saved main JSON response on
the 1,024-token prompt, including all 64 greedy tokens. Their peak
process RSS readings were 2,197,012,480, 2,197,700,608 and
2,172,190,720 bytes respectively. Each includes the loader, model, tokenizer, workspace
and prefill. These separate single runs do not measure an RSS
difference or a speed ratio. The CLI check covers one prompt
and cannot establish general model quality.

## Reproduce

Run from the repository root with the pinned revisions available.
The offline receipt tests need Python 3.10+ and the standard library.
The optional source export requires Git, Go and the history used in
[the original screen](../../../../../protocol.md). To test a single
policy, pass N to the exporter for the compact candidate or Z for
the prior reference. The other identifiers reconstruct archived
experiments, some with known descriptor failures.

```sh
p=validation/performance/m4-llama-gate-reuse
r=$p/order/residency/attention/row
j=$r/waits
python3 -B -S -m unittest discover -s "$p" -p test_dual_waits.py
tmp=$(mktemp -d)
python3 -B -S "$j/report.py" > "$tmp/dual-replay.json"
cmp "$tmp/dual-replay.json" "$j/result.json"
base=8d8f0c73c9d7f6b7251e8a9d2bb642a24c1a3f04
mkdir "$tmp/src"
git archive "$base" | tar -xf - -C "$tmp/src"
python3 -B -S "$j/export.py" N > "$tmp/policy.patch"
(cd "$tmp/src" && git apply --check ../policy.patch && git apply ../policy.patch &&
 go test -race -count=1 ./cmd/monolith &&
 CGO_ENABLED=0 go build -trimpath -buildvcs=false -o monolith ./cmd/monolith)
```

For new measurements see the [collection instructions](measure.md).
The earlier [experiments](exploration.md) and [fixture hashes](verified-ladder.json)
are retained with the selected results.
