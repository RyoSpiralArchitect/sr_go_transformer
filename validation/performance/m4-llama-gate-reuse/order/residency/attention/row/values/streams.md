# Longer same-engine requests for the native candidate

If the native candidate matches its control outputs and lowers the
median dual time relative to both controls in both fixed-parent
processes, check persistence with the same [64-token engine
protocol](../waits/long.md). This is a separate observation. Keep
the fixed-parent decision intact, even on a failed check.

Reuse the four-worker engine, model, prefix, numerical workspace,
release checks, output digests and AC, load, memory and storage
preflight. Put the three forward methods in one compiled process.
Default to N for the initial prefix fill. Publish Z, N or A only
between fully released launches in the test. The actor reads the
choice once per forward before entering a layer. N and A can share
callback slots. Swap the saved callback pair only when entering or
leaving Z.

Warm with dual N, A, Z. For the two passes visit the same single
and dual prompts in the same order as in the earlier two-arm study.
For each set of six mixed dual groups use the first six permutations
from [the replay study](protocol.md). For each set of four mixed
single groups use the first four permutations. Reverse each
permutation in pass two. After the third mixed dual group include
AA in the first pass and ZZNN in the second. Keep every launch,
including any where both requests do not start on the same tick.

This yields 69 launches, 114 streams of 64 tokens and 7,296 generated
tokens after the prefix fill. Require the previous full ID and text
digests and the first eight ID digests on every stream. Check the
prefix, consumption, release and capacity counts each time. Report
all I/O. Project onto A/Z and A/N, each with 12 paired dual and 8
paired single comparisons. The primary metric is time through
completion and release of the slower request. Report pass and
order medians, first, eighth and last arrivals, time after the
eighth token, gap tails, totals, CPU and peak retained bytes.
Keep the same-arm controls separate. This cannot establish a
comparison against main or between standalone processes.
