# Llama Gate/Up latency follow-up: prospective protocol

Status: specified for a future M4 run; **no measurements for this protocol have
been acquired**. This document separates effect estimation from mechanism
diagnosis. The offline archive audit is retrospective and cannot change the
original decision. Freeze this file, the runner, schedule, source identities and
build receipts in a commit before acquiring the prospective panel. Missing
instrumentation described below must be implemented and validated before its
diagnostic panel is run; this document does not claim that the existing
`llama.py` already implements it.

## 1. Identities and the unchanged decision

- Archived experiment: PR #117, commit
  `3b7ede2c4e194aad86e597d2fc8f6a8a5fdd5193`.
- Production source baseline:
  `7f8c0adaaa4ece48b89fb0291aa6dc6044f06b16` (#116).
- Model: the local Llama 3.2 3B snapshot identified by the complete file hash
  map in `llama/result.json`; 28 layers, dimension 3,072, hidden dimension 8,192,
  24 query heads, eight KV heads, Q4-mixed weights, FP16 KV.
- Four persistent executor workers, one session, prefixes 128 and 1,024, seven
  post-prefill forwards per replay. Use Go 1.27.1 and stage all production Go and
  assembly sources; record binary, source, configuration and protocol hashes.
- A is the separate Gate and Up projections. B is the exact archived
  `trialProjectGateUp` route, including its input eligibility guards and use of
  the same packed matrices, scalar reduction order and output tiles.

The historical advance rule stays exactly as recorded in `llama-protocol.md`
and `llama_score.py`: at **each** prefix, the median of the four paired B/A
ratios of **seven-forward sums** must be at most 0.98, at least three of four
pairs must be faster, and both AB and BA order medians must be below one; exact
outputs and 196 candidate grouped calls are required. The stored 128-token
panel failed this rule. The new endpoints below are diagnostic estimates and
cannot turn that result into a pass, select a production default, or substitute
for the fresh ordinary-runtime confirmation and compatibility checks required
for adoption.

The archived `calls=196` field counts calls to the grouped helper. Baseline
`calls=0` does **not** mean zero executor dispatches. For Gate/Up alone the source
predicts 392 separate joins versus 196 grouped joins per seven-forward replay,
or 1,568 versus 784 submitted four-worker jobs. Instrument these independently
in a diagnostic build. Do not relabel these as counts for the entire model.

## 2. What the archived timing can and cannot identify

The existing `runContextSweepDecode` timer surrounds `m.prefillBorrowed` for
each forward. Logit hashing and greedy token scanning occur between those
intervals. Hashing the full committed KV and closing each fork occur between
replays. Those activities are outside the seven-forward sum but can affect the
next interval's caches, allocations or scheduling. Preserve their placement
and implementation across A and B. Report the sum as timed forward work, not
request latency, time to the eighth token, or wall time for the whole replay.

The step median describes a central statistic of seven changing token/context
positions. It is not an observed counterfactual free of OS or memory stalls.
Likewise a maximum or excess over the median is a distributional observation,
not a labeled scheduler pause. A whole replay can be slow; seven steps are not
independent replications. In the archived 1,024-token fourth pair, the baseline
median is elevated as well as its maximum, so a few isolated maxima are not a
complete explanation of the sum discrepancy.
At 128 tokens, the candidate replay maximum is larger in three of four pairs
despite the candidate step median being smaller in all four. Report this
disagreement explicitly instead of treating "median improved" as "tail improved."

Same-resident execution is supported by the archived runner source. The
archive lacks PID, monotonic replay boundaries, scheduler events, hardware
counter measurements and thermal/power state. It cannot independently establish
those mechanisms or estimate a population p99 from each seven-step replay.

## 3. Prospective uninstrumented estimation panel

### Fixed sample size and order

Acquire **12 fresh resident processes**, indexed 0 through 11. Each process
loads the model once and retains the same model and executor for all its A/B
comparisons. Within a resident each prefix has 32 complete adjacent pairs,
seven measured steps per replay. Thus each prefix has 384 pairs and 2,688
measured steps per arm. The unit of pairing is a replay pair; the process is
the uncertainty cluster. This is a bounded diagnostic sample, not a power claim
for a 2.2% effect or rare scheduler events.

Use prefix order `[128, 1024]` for even residents and `[1024, 128]` for odd
residents. Materialize each prefix independently from the same frozen prompt
IDs so reverse order does not depend on a progressively extended cache. Hold
both page-aligned root caches immutable during their replay panels; every
replay forks the relevant root and starts from its identical initial logits.

For each prefix in each resident:

1. Collect and retain 16 A-only calibration replays. They set a common tail
   threshold below and are excluded from the estimation panel by design.
2. Run exactly four warm-up replays, A, B, B, A. Retain their timings and
   correctness records; do not add warm-ups when observations look unstable.
3. Run 32 pairs. Even residents repeat pair orders `[AB, BA, BA, AB]` eight
   times; odd residents repeat `[BA, AB, AB, BA]` eight times. Each resident and
   prefix therefore contains exactly 16 AB and 16 BA pairs. The per-pair row
   order and all pair/step indices are written to a schedule before the run.

Keep seven steps because that preserves the original per-replay workload;
obtain more information by repeating pairs, not by silently extending one
trajectory. Keep all prefixes, pair orders and step positions visible in the
report. Deterministic balance is not random treatment assignment, so do not
apply a randomization test that assumes randomized labels.

Run the 12 processes in three predeclared acquisition blocks of four process
starts, with a fixed 60-second gap between residents and a fixed 10-minute gap
between blocks. Record actual gaps; do not wait adaptively for favorable
latency. These are process restarts on one host, not 12 independent machines or
12 guarantees of independent OS conditions.

### Host state and replay receipt

Use the same M4 host, AC power setting, OS build, compiler, model, corpus,
executor count and memory format throughout. Set and record `GOMAXPROCS=4`,
matching `isolated_go_environment` and the existing `TestHFContextSweep`
precondition. Record the host's logical CPU count separately; do not use that
count to change the Go execution limit. The historical journal does not carry
an explicit environment field, but its runner sets this limit and its test
rejects any value other than four. Also record the isolated Go environment,
native Q4 selection, Go runtime version and resolved GC settings. Do not alter
governor, scheduling priorities, unrelated jobs or system policy to obtain
better timings. Check owned workload contention before starting and record
environment changes; no timing-based run deletion or automatic replacement.

Write a start record before any replay and a replay record immediately after
each replay, including failed/partial replays. Flush outside measured intervals.
Required fields are protocol/build/model/prompt hashes, resident ID, PID,
prefix, phase (`calibration`, `warmup`, `estimate`), pair ID, declared AB/BA
order, replay ordinal, treatment, monotonic replay begin/end and each forward's
relative start/end, seven raw durations, initial/final root positions, cache
payload size, output hashes, token IDs and call counts. Record time spent
between timed forwards and between replays separately; do not fold it into the
original sum metric. Store the host metadata and errors with the same resident
ID. Use integer nanoseconds for new clocks and retain full-precision archive
seconds without rounding them through milliseconds.
Reuse the two forward-boundary clock reads for the primary timing receipt;
record extra metadata outside those spans. Compare a minimal-receipt fixture
with the new receipt recorder before freezing the runner, so metadata capture
does not silently introduce per-layer timers into the estimation panel.

Check exact logit SHA256, live KV SHA256, all token IDs, payload bytes and
expected committed positions against the ordinary reference at every replay.
Equality means byte identity of the values being hashed, not tolerance or only
matching the argmax. The comparison must not share mutable appended cache
pages between replays. Assert that the root caches remain unchanged. Count
candidate helper invocations separately from all joins and submitted jobs.

A mismatch, nonfinite/nonpositive time, missing event, duplicate pair, incorrect
schedule or incorrect call count invalidates the affected comparison. Keep its
raw evidence and stop the process on correctness failure. Do not replace it
with a successful pair. A 90-minute overall acquisition budget excludes the
fixed inter-block gaps; on exhaustion retain an incomplete panel, identify the
missing prescribed cells and make no completion claim. Host interruption or
resource failure similarly produces an incomplete receipt; a later attempt is
a separately named run with an explicit reason. A slow positive duration alone
is never an invalid record.

## 4. Freeze typical and tail estimands separately

Let `t[v,r,k,j,s]` be the seconds for arm `v` (A/B), resident `r`, prefix `k`,
pair `j` and step `s=1..7`. Prefixes are analyzed separately.

### Primary typical-latency endpoint

For each replay compute `m[v,r,k,j] = median_s(t[v,r,k,j,s])`. For each pair
compute `R[r,k,j] = m[B,r,k,j] / m[A,r,k,j]`. The resident estimate is the
ordinary median of its 32 ratios, and the panel estimate is the ordinary median
of the 12 resident estimates. Specify the ordinary arithmetic mean of the two
middle values for every even-sized median. This preserves paired ratios and
gives each resident equal weight. It is not a ratio of pooled step medians.

Also report each resident's paired median separately for AB and BA, their
difference, all pair ratios, the number of ratios below one, and results at
each matched step position. These checks expose order drift and positions that
do not behave like the median. The new median endpoint has no retroactive
0.98 adoption threshold.

### Primary tail endpoint: excess-event probability at a common threshold

Before the A/B estimation panel for a resident/prefix, freeze

`tau[r,k] = 1.25 * median(calibration_A_replay_step_medians)`.

The multiplier 1.25 is a prospective definition of an elevated forward, not a
claim that the excess is caused by the OS. The same threshold is used for A and
B; never derive separate arm-specific thresholds or recalculate it from the
comparison results. A strict `t > tau` is an exceedance; equality is not.
Retain the 16 calibration medians and the numerical threshold in the receipt.

For each resident, compute A and B exceedance fractions from all 32 x 7 steps
and their difference `D[r,k] = fraction_B - fraction_A`. The panel tail endpoint
is the arithmetic mean of the 12 paired resident differences, reported in
percentage points with both arms' event counts and denominators. A negative
value favors B. If both arms have zero events, report zero observed events and
limited sensitivity, not proven equal tails or a guaranteed p99 improvement.

Keep as prespecified secondary tail descriptions: all replay maxima and their
paired ratios; mean positive excess `mean(max(t-tau,0))` in seconds per step;
maximum-minus-median in each replay; and each resident/arm's nearest-rank p95
and p99 (`sorted_times[ceil(p*n)-1]`). Report maximum values with their precise
resident, pair, arm, replay order and step index. Pooled p99 values from 2,688
steps per arm/prefix are descriptive and correlated; seven-step maxima are not
per-replay p99 estimates. Median shifts can also move observations across the
common threshold, so this endpoint does not isolate a unique latent "stall
process."

### Total elapsed, distribution and uncertainty

Independently report seven-step sums, mean step, full ordered step arrays,
sorted step arrays, quartiles, min/max and paired B/A ratios. Preserve the
historical four-pair score separately and unchanged. For attribution of a sum
only, use the arithmetic identity

`sum(t) = 7*median(t) + sum(t-median(t))`.

The second term is a **signed** residual: it includes below-median steps and
can be negative. If positive excess and below-median deficit are reported, keep
both so their difference reconstructs the residual. Neither term is an
identified OS delay; do not remove the maximum or winsorize any primary data.
Leave-one-pair-out summaries and removal-of-one-maximum arithmetic may be
reported only as explicitly labeled retrospective sensitivity calculations.

For each prefix, report 95% percentile bootstrap intervals using 20,000 draws,
seed `11720261210`, resampling the 12 complete resident clusters with
replacement. Recompute the typical and tail panel endpoints in every draw;
never treat 2,688 steps as independent samples. Include the acquisition-block
breakdown and the full resident table. These intervals are conditional on this
host and the chosen calibration/schedule and rely on approximate exchangeability
of residents; persistent cross-resident or block drift weakens that assumption.
Do not claim universal CPU performance or a multiplicity-adjusted discovery
from overlapping auxiliary views. Typical and tail estimates remain separate
even when they disagree; no composite favorable score is permitted.

## 5. Mechanism panels and opposing predictions

The original change couples one fewer global join with different interleaving:
each lane now computes its Gate range and then its Up range, while A waits for
all Gate ranges before dispatching Up. It also changes guard/wrapper work. On
the eligible native singleton path, A's two `linearQ4Into` calls each check
`quantizedNarrowInputsFit`; B checks that predicate once in `llamaTrial` and
then calls `linearQ4Range` directly. A reuses `e.q4Fn` and `e.linear`, whereas B
constructs a capturing callback at each grouped helper call. Measure actual
allocation and escape behavior; a new callback is not by itself proof of a
new heap allocation. The matrix representation and per-output reductions are
unchanged, but total auxiliary work and memory history need not be. Equal
logical matrix bytes do not establish equal cache traffic, bandwidth or
memory-stall time. More than one mechanism may contribute.

| Hypothesis | Additional observation/control | Evidence expected if important | Remaining limitation |
| --- | --- | --- | --- |
| Dispatch and joining overhead | Count phase-specific submissions/completions; timestamp caller enqueue/wait and worker start/end. Compare B with B plus one four-job no-op dispatch after Gate/Up, and measure one versus two no-op joins in isolation. | A spends more on enqueue-to-worker-start or completion-to-caller-resume; adding a join back reduces B's benefit; a low-work control shows a repeatable join cost. | The sham barrier occurs at a different position and can alter cache/scheduling; subtracting no-op cost is not a causal decomposition. |
| Eligibility scans and wrapper/callback overhead | Count and time Gate/Up input-fit scans separately; compare B with B plus one additional checked scan, and use a matched-wrapper microbenchmark with callback construction/reuse held fixed. Measure allocations and inspect compiler escape diagnostics. | Some benefit disappears when scan work is restored, or changes with callback reuse while join counts remain unchanged. | The extra scan also touches input caches and its location differs from A; compiler diagnostics do not measure runtime allocation or wall time. |
| Memory traffic or cache locality | A/B with identical captured inputs and packed matrices; repeat both with Up-before-Gate order; collect supported memory/cache/stall counters in separate runs, and compare fixed hot replay with a declared footprint sweep. | Benefit depends on matrix order or working-set regime and accompanies changed cache/traffic/stall measurements while job counts stay as prescribed. | Footprint changes also change compute and concurrency. Equal logical byte counts or CPU-profile time alone cannot prove a bandwidth mechanism. |
| Go or OS scheduling | Fixed trace windows for A/B; correlate forward and lane tails with Go runnable/blocked intervals and, if available, OS thread off-CPU intervals/context switches. | Tails coincide with delayed worker start/resume or large off-CPU intervals; worker compute spans need not all increase. | Go tracing observes goroutine scheduling, not a complete OS explanation. A slow worker span can include preemption; wall minus CPU is not automatically memory delay. |
| GC, allocation or page activity | Outside timed forward spans record allocation/GC counters, process CPU time, page faults and context-switch deltas per replay; retain runtime GC trace in a separate panel. | Elevated events accompany long replay gaps or forward tails, possibly in both arms or later positions. | Per-process counters are aggregate and not per-layer causes. They can be consequences or common responses to other activity. |
| Frequency, thermal state or common drift | Record available power/thermal/frequency telemetry and chronological order; retain prefix/order/block stratification. | Neighboring A/B replays, broad seven-step shifts or later blocks slow together rather than a single Gate/Up segment changing. | Telemetry may be coarse/unavailable; correlation alone does not establish a cause. |

### Bounded diagnostic design

Use new, separately identified residents; do not turn on detailed timers,
traces, CPU sampling or hardware-counter collectors in the primary estimation
panel. All model variants retain exact-output checks, same resident A/B,
fresh KV forks, four workers, both prefixes and seven steps.

1. **Worker events:** three diagnostic residents, eight AB/BA pairs per prefix
   with the same balanced four-pair pattern. Preallocate event storage before
   measurement. Record layer, projection, dispatch ID, task-range ID, worker
   ID, enqueue, start, compute-end and completion acknowledgment timestamps.
   Each task range has its own output slot; do not log or allocate in a worker
   inner loop. A task-range ID is not a physical worker identity: jobs use a
   shared channel. Record the caller's joined span separately from the sum of
   worker spans; overlapping intervals cannot be summed as elapsed time.
2. **Join sham, wrapper and memory order controls:** four additional residents; for
   each prefix compare A vs B, B vs B-plus-no-op-join, separate-vs-joined
   Up-before-Gate, and B vs B-plus-one-extra-input-fit-scan. Each contrast has
   eight balanced pairs. Freeze a Latin-square contrast order across four
   diagnostic residents. The extra scan uses the
   same normalized input and predicate and checks its result; never remove an
   original safety check. Count scans and record its exact placement before
   dispatch. It remains a cache-touching control, not an isolated subtraction
   of guard cost. The no-op join is placed after both
   projections and before activation and keeps the same eligibility guards.
   Submit it through `e.parallel(4, 2*8192*3072, callback)` so the executor's
   work-size threshold does not accidentally run the sham inline. Four jobs
   do not guarantee four different workers wake: record worker IDs and retain
   this limitation when interpreting the control.
   The reverse-order controls use the same output buffers and wait for both
   projections before activation. Record exact values and dispatch counts for
   every control. These triangulate the hypotheses; none changes only a single
   abstract "dispatch cost" in an otherwise identical hardware history.
3. **Trace windows:** four more residents, two per prefix, with four balanced
   pairs in each of instrumentation-off and instrumentation-on conditions.
   Reverse off/on condition order between the two residents at each prefix. Freeze all trace
   windows before execution; never trace only a previously observed slow pair.
   Use Go `runtime/trace` task/region labels for replay, forward and projection;
   discover OS trace and hardware-counter capabilities on the actual host and
   save the available templates/counters, tool versions and permission errors.
   Unsupported counters remain missing; no inferred cache-miss counts or
   fabricated off-CPU times. Do not silently enable extra privileges or change
   host policies.
4. **Microbenchmarks:** capture the already checked normalized inputs for
   layers 0, 13 and 27 at steps 1 and 7, with original packed weights. In a
   separate isolated process run 1,000 balanced projection pairs per captured
   cell after 20 fixed warm-up pairs. Compare actual matrices in a hot loop,
   fixed register-only callbacks, and output-row counts 512, 2,048 and 8,192
   using identical four-way partitions within each cell. Mark changed shapes
   as synthetic controls; do not extrapolate their rates into full-model
   savings. Counter-enabled and counter-disabled trials are separate.
   Register-only callbacks must retain a checked per-task result sink outside
   the timed loop so the compiler cannot remove their work; use disjoint sink
   slots and a race check instead of a shared unsynchronized accumulator.
   Include matched callback construction/reuse in the captured-input controls;
   use the same policy in both arms of each such contrast, and retain the exact
   archived A/B callback policies in the primary panel.

Instrumentation-off/on comparisons quantify observer effects for the chosen
probe, but do not justify subtracting one estimated overhead from every
forward or pooling traced timings with primary timings. Keep GC, memory and
scheduling diagnostics as associations unless the controls discriminate them;
if counters or traces remain uninformative, report the mechanism unresolved.

## 6. Offline deliverables and execution boundary

The current change supplies an archive reader, independently reconstructed
metrics, correctness/integrity validation and synthetic/archive regression
tests. Those require Python and committed receipts, not M4, model downloads or
new inference. They can establish that the archived arithmetic, pair ordering
and stored equality evidence are handled correctly. They cannot validate a
new M4 throughput estimate, the physical cause of a delay, or the future
runner's collection of clocks and hardware events.

Before the prospective run, implement the new event schema and fixed schedule
in an isolated probe derived from `llama.py` and
`llama_gate_test.go.txt`; preserve the production source. Test schedule
balance, calibration-before-estimation, common threshold use, all-step exact
hashes/IDs, replay/root-cache lifetime, phase-scoped call counts, incomplete
receipts, numeric validation, cluster boundaries and deterministic analysis.
Compile the Darwin arm64 probe and run portable fixture/race checks where
available. Commit the resulting runner and final build manifest before any
M4 measurements. A compilation or synthetic fixture pass must be reported as
such, never as measured hardware speed or real-model output equality.

### Source anchors

- [`llama-protocol.md`](llama-protocol.md): frozen historical advance rule.
- [`llama_score.py`](llama_score.py): historical sum-based reconstruction.
- [`llama.py`](llama.py): isolated staged build, model hashes, same-process
  replay insertion and source guards.
- [`llama_gate_test.go.txt`](llama_gate_test.go.txt): candidate, schedule,
  grouped helper counts and equality checks.
- [`context_sweep_perf_test.go`](../../../cmd/monolith/context_sweep_perf_test.go):
  `forkContextSweepCache`, `runContextSweepDecode`, timer and hashing boundaries.
- [`monolith.go`](../../../cmd/monolith/monolith.go): `kernelExecutor.run`,
  `kernelExecutor.parallel`, `linearQ4Into` and `linearQ4Range`.
- [`compare_inference.py`](../../../scripts/compare_inference.py):
  `isolated_go_environment`, including `GOMAXPROCS=4`.
- [Go runtime/trace documentation](https://pkg.go.dev/runtime/trace): Go
  execution events and user tasks/regions; not a complete OS scheduling trace.
- [Apple CPU Counters guidance (WWDC25)](https://developer.apple.com/videos/play/wwdc2025/308/):
  prospective counter tooling; availability and selected counters must be
  recorded on the actual host.
- [Apple Thread State Trace guidance (WWDC23)](https://developer.apple.com/videos/play/wwdc2023/10248/):
  prospective Thread State Trace support, distinct from Go goroutine tracing.
