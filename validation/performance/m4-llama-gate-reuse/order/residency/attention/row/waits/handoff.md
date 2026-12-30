# Continuing two-row QKV directly into attention

The clocked four-arm study found that the final callback's start lag
usually outweighed the delay after its completion. Most traced worker
wakes ran on a Go P that transitioned from idle between the wake and
resume. Avoid an additional dispatch per layer by retaining the two
KV heads of each lane for both sessions through RoPE and attention.
Keep the single-row code untouched.

- Z retains the existing selected single path and ordinary dual path.
- P groups the two projection families with the original channel joins.
- D starts from P. Hand off the projected lanes directly to attention.
- E adds the same last-completion WaitGroup to D.

Use the same [eligibility](protocol.md) plus a shared four-lane
attention plan and the current native shape, range, bias and
normalization guards. Reuse 4,096 of the 16,384 unused Gate elements
to hold both pairs of FP16 planes as exactly representable integers.
A lane visits the two sessions serially, reusing its score vectors.
Publish only complete rows in original row-major order after the join.
On invalid data report the first failing element of the first invalid
row. The committed positions must not advance on error. Keep every
existing single-session route, the four-output reduction order,
FP16 conversion, head, admission budget and worker count.

Repeat the [clock and trace comparisons](protocol.md) as U and V.
Expect 225, 141, 113 and 113 dual groups respectively. Verify all
group shapes including both sessions' attention work, cancellation,
FP16 failure ordering, exact output and reuse. Use J as the ordinary
build with the same [readiness block](readiness.md), then the identical
200-replay schedule. Remap ZWPC to ZPDE throughout. Compare P/Z,
D/Z, E/Z, D/P and E/D. Use the same thresholds against Z. To advance
a new handoff, also require a lower dual median than P. Choose the
lowest qualifying dual ratio, retaining P if only P passes. No cross-run
timing ratios or retries on noisy measurements. Keep the first
screen and its separate readiness follow-up intact. Any qualifying
candidate still requires a direct test before adoption.
