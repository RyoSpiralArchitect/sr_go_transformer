# A single pending KV row

Freeze this comparison before timing. Use the existing [four-worker handoff](../protocol.md)
on the same Apple M4 with Go 1.27.1, Llama 3.2 3B Q4-mixed, FP16 KV, 1,024
prompt tokens, one session and seven ordinary greedy forwards. Keep the
same shared channel, four jobs and one join per QKV through attention,
same arithmetic, and the same successful commit after validation.

| Arm | Where the new half words live | Additional retained backing | Owner commit |
| --- | --- | ---: | --- |
| F | Previous shadow of a 32-row page | 131,072 B | Copy the row |
| R | One typed row | 4,096 B | Copy the row |
| B | First 2,048 inactive Gate slots as exact integer codes | 0 B | Convert codes to uint16 |
| D | One 512-word local buffer per active lane | 0 B | Encode again from unmodified K and V |

All new arms read earlier rows from the cache. No mutation of the live
cache before the join, even at the last offset or if another lane fails.
Require bit-identical projected tensors, attention output, cache, error
index and successful retry in differential tests under the race detector.
Report Gate bytes touched and local stack storage separately from
retained backing, workspace capacity and Go heap allocation counters.
The compared memory quantity is additional retained KV scratch per
workspace. Do not extrapolate to peak RSS or the model's memory footprint.

Use [the previous schedule](../panel.py) with MACF mapped to FRBD.
Run two fresh residents, one at a time, rebuilding each executor and
starting from the same immutable prefix on every replay. Cover every
permutation once across the 24 target quartets. Include same-arm pairs
and warmups separately. Reverse the order of cells and of the four
control rotations between passes. Bypass controls use one 128-token
session and two 1,024-token sessions. Require 113 parallel calls per
target forward and 225 on both controls, exact IDs, logits and KV
digests, parent verification, and the expected retained bytes in all
arms. Exclude only planned warmups and same-arm repeats. No job clocks.

Use 60 s stable AC, normal power, at least 50% free memory and no new
swap-outs at preflight. Hold 30 s before the panel, 10 s after loading
and at least 60 s with 43% free between residents. Record any load-time
swap changes. Stop on a guard failure, including new swap-outs outside
loading or free memory below 30%. Keep interrupted receipts separate.

Compare within-quartet ratios against F. Report median step, seven-step
elapsed, maximum, CPU time, both passes and relative orders, wins, worst
step and steps over 100 ms. To shortlist a memory reduction require
target elapsed, median step and CPU ratios at most 1.02, maximum at most
1.05, elapsed within 3% in each pass and order, and elapsed within 5%
on each bypass control. Prefer no additional retained backing, then
lower median elapsed. Use the [prior stricter criteria](../../protocol.md)
for a speed claim, excluding its wakeup criterion since the dispatch
counts must stay fixed. A shortlist is for an independent direct build
check. This screen alone cannot promote a runtime change.
