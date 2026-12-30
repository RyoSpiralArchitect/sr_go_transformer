# Reducing two-session handoffs

Use the [reference trace](reference.md) to choose two independent
interventions. Keep the [Z single-row implementation](../static.md)
in all four arms. The existing owner, four reusable goroutines, job
channel, static partitions, Q4 kernels and FP16 KV ownership stay
fixed. Each row has its own cache. The trials apply only on Darwin
arm64 with native Q4, four workers, Llama 3.2 3B geometry, two
one-token rows with both end positions in [1024, 2048) and FP16 KV.

| Arm | Completion | Project Q/K/V and Gate/Up |
| --- | --- | --- |
| Z | four channel receives | five groups |
| W | one reusable WaitGroup | five groups |
| P | four channel receives | two groups |
| C | one reusable WaitGroup | two groups |

For W and C, the single owner adds all tasks before the first send,
waits once, then may reuse the counter. Each worker releases the
borrowed job before signalling. The shutdown WaitGroup remains
separate. For P and C each lane visits its usual quarter of each
matrix. Keep both FFN range checks. Keep RoPE, cache writes, attention,
SwiGLU, Down and the output head in place. Expect 225 dispatches per
dual forward in Z and W, 141 in P and C. Single controls expect 113
at 1,024 and 225 at 128. No spinning or extra row or page backing.

## Three independent observations

Keep the same pinned model, build, parent, exact output, AC, memory
and swap checks as in [the trace](reference.md). Use one private heap
resident and a persistent executor per observation. Restart each cell
with new workspace and its original parent. Reclaim loader garbage
before a cell. Use seven greedy forwards per replay including warmups
and controls. Verify the parent again after the cell. Save interrupted
attempts separately and restart only from a new preflight.

1. G adds padded per-job timestamps and physical worker indices. Use
   two passes, dual then target, then target then dual. Each pass has
   one warm quartet and four rotating measured quartets per cell,
   reversed arm order in pass two. Check every dispatch shape. Split
   the path to the last callback finish into time before sending that
   job, send initiation to callback entry, callback duration and last
   callback finish to owner join. The sum is the group span. Retain
   the enqueue span, entry spread and lag of every job as overlapping
   diagnostics. A worker can take several jobs. Time outside parallel
   groups is a residual.
2. R uses the ordinary T executable with Go test trace, one pass
   through dual and target, same warmup and four rotations. Use the
   reference wake parser. Count actual sleeps, runnable delays and
   preemption gaps. Time blocked waiting for completions includes
   computation. Neither diagnostic estimates uninstrumented speed.
3. T has no internal clocks, counters or trace. Select the arm
   before each replay. Use the existing [four-arm schedule](../../panel.py),
   remapping MACF to ZWPC and giving dual the full target schedule.
   Run short, target, dual and then the reverse. Across both passes
   use all 24 dual permutations, eight same-arm pairs, eight mixed
   quartets per single control and six warm quartets. Keep all samples.
   Sum per-step user and system process CPU separately from elapsed
   time. Never interpret their difference as scheduling delay.

## Selection before direct comparison

Use mixed quartets only, pairing each candidate with Z in the same
quartet. Score the median ratio of sums of seven forward durations.
Report both passes, both relative orders, typical and maximum step
ratios, absolute tails, wins, CPU, workspace and same-arm noise.
Inspect marginal contrasts W/Z, C/P, P/Z and C/W to distinguish
effects. Require at least 1% dual improvement, 15 of 24 wins, gains
in both passes and both relative orders, median paired CPU ratio at
most 1.01, typical step at most 1.00, maximum at most 1.02, and at
most 1.02 elapsed on each single control. Require exact identities,
unchanged float and KV storage, no new staged backing and zero
timed major faults or block inputs. Prefer the lowest dual ratio
among passing arms. If inconclusive, retain the result and isolate
the mechanism before a new comparison. A screen cannot authorize
a runtime change. Require a separate comparison of direct binaries.
