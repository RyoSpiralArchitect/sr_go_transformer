# Which barrier matters?

The first two screens point to P. The handoff study was sensitive
to background load and failed the controls. In G, time outside the
worker groups had a median of 3.454 ms per dual P step. Measure one
specific interval in that residual. The owner currently applies
SwiGLU to 16,384 elements after each Gate/Up join. Move the same
element-wise operations to the worker owning both ranges before it
signals completion. Workers on disjoint ranges need no intervening
barrier. Preserve the Up writes, in-place Gate result, division,
rounding, both original range checks and the exact input to Down.
Only change this placement when the two projections run together.

| Policy | QKV | Gate and Up | Activation | Dual groups |
| --- | --- | --- | --- | ---: |
| Z | separate | separate | owner | 225 |
| Q | together | separate | owner | 169 |
| P | together | together | owner | 141 |
| S | together | together | worker | 141 |

Use the [original conditions](protocol.md) for all four policies.
The channel join stays in every arm. Compare Q/Z, P/Q and S/P to
isolate the three changes. Compare P/Z and S/Z for the cumulative
effect. The two single-session controls always bypass the changes.
There is no attention handoff or extra KV scratch. Require all
route, numerical, capacity, error and cancellation checks again.

X uses the G schedule, replacing W, P and C by Q, P and S. After
each step, subtract the timestamp of each previous join from the
beginning of the next dispatch. Record these gaps per destination
phase. The gap before Down includes the owner's activation and
dispatch preparation, plus any descheduling. Include the preceding
Gate/Up span and the Down span to check for shifted costs. The
first dispatch has zero preceding gap. Record the residual outside
the first-to-last dispatch span separately. No additional clock
reads. Expect a smaller median gap before Down in S than in P,
and a potentially longer Gate/Up group.

Y uses the H schedule including 12 readiness calls and 200 ordinary
replays. No diagnostic clocks inside the executor. Keep every
outlier. For these additional collections require the same AC,
memory and swap guards and 60 seconds with one-minute load no higher
than six before loading, leaving room for four workers. Preserve
any failed preflight separately. Record load outside the timing
window. Never remove individual replays based on host load.

Apply all [original elapsed, CPU, direction, tail, single and I/O
limits](protocol.md). To advance S or Q also require lower paired
dual elapsed than P, at least 15 wins against P, and a reduction
in both passes and relative orders against P. To advance S require
a smaller gap before Down in X as well. If both pass take the
smaller paired median against Z. P is a control for this study.
Its previous comparisons stand independently. A passing arm
requires an independent confirmation before considering adoption.
