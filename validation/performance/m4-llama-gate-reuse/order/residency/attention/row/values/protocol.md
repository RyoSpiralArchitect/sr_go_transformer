# Three-head value accumulation on the M4

Freeze this follow-up before measuring its first replay. The existing
[compact comparison](../waits/one.md) missed its two-percent target in
one order. Its slowest callback bodies included time in attention.
That observation motivates this experiment. It does not establish a
cause for that delay.

Use a single private Llama 3.2 3B Q4-mixed model on the M4. Keep four
Go Ps and four workers. Retain the same 1,024-token single and dual
parents, the 128-token single control, seven forwards, FP16 pages and
original validation of tokens, complete logit hashes, KV, positions
and capacities. Borrow Gate as before. Keep Up and the join before
Down. Keep the two compiled controls and the candidate on the same
weights, workspace and worker pool, with one indirect call at the
same site and no event counter during measurements.

- Z is the earlier single-session Gate loan on this PR.
- N is the compact 141-dispatch dual comparison. Use its original
  forward method, with the original helper names. The new field
  in the local attention plan defaults to false.
- A is N with one additional native FP16 value kernel for groups
  of three query heads of width 128. Use the same eligibility as
  the two-session grouping in N. The flag is in existing padding.
  Only the three-head shared-page path may act on it. Leave score
  calculation, softmax, step order and the other shapes alone.

All three share the compiled helpers, including the guard on the
native value branch. No interpretation as a comparison of separate
executables or of the main branch. Before timing, run the synthetic
switch in order ZNAANZ for two and one sessions. Wrap the kernel
only during that test and check page call counts, restoration,
backing, output hashes and equality to the prior control.

## Sequence

Use one fresh process per order, forward then reverse. Finish one
before loading the next. Require the same minute of normal AC power,
one-minute load at most six, at least 60% reported available memory
and no swap growth, 4 GiB disk headroom on admission, 30-second
pre-load hold including the memory condition, 10-second loaded hold
and existing power and memory guards. Preserve every interruption.
A stop before any replay is a separate admission record. Do not
substitute for a timed replay or remove a pair.

Use the same readiness and two passes as the previous experiment.
In the first process the readiness and warmup groups are ZNA.
For each pass visit the same three cells in the same order as in
the compact comparison. Map its two ZZ groups each to ZZNN and
its two NN groups each to AA. For the 12 mixed dual groups use

    ZNA ANZ NAZ ZAN AZN NZA ZNA ANZ NAZ ZAN AZN NZA

For each set of four mixed single groups take the first four
entries. Reverse the order within each group in pass two. In the
second process reverse the order within every group relative to
the first process, including readiness, warmups and controls.
Each process has 9 readiness and 162 other replays. Every mixed
dual permutation occurs four times per process. Report each
process on its own.

## Decision

Project onto A/Z and A/N from the same raw groups. Each projection
has 24 mixed dual and 8 mixed pairs per single control per process,
with four same-arm dual pairs per arm. Retain all observations.
Use the [original decision](../waits/direct.md) for each contrast
with the readiness I/O check. Check the entire three-arm record
for both I/O gates. Require all eleven checks, both comparisons and
both orders for a positive fixed-parent result. Report wins,
ordinary and worst steps, single tails, total CPU, retained bytes
and allocation medians. A positive fixed-parent result can justify
a separate sustained stream test. It alone cannot change defaults.
