# Separating residency faults from dispatch changes

The first ordinary screen failed its zero-I/O requirement. Its
11 major faults occurred in five steps of the first two single
cells. Eight were in warmups, three in mixed runs. No block inputs
were counted. The dual sample had no timed faults. The time series
does not identify the faulting mappings.

Make one fresh private-heap comparison H using the exact same T
binary, same parent checks, AC and swap guards, and the same
[predeclared schedule and thresholds](protocol.md). Add a distinct
readiness phase before starting that schedule. Once each at short,
target and dual in that order, run Z, W, P and C over their seven
greedy forwards. Check all 12 readiness signatures, all three
parents, and retain every timing and I/O count separately. Do not
retry the readiness phase or gate startup on its fault count.
Reload each parent and reset work as usual before the scheduled
200 replays, including all 24 original warmups. Any major fault or
block input in those 200 replays still prevents a passing screen.
Memory and power guards apply throughout. Compare only within
each run. A second collection may differ for other reasons.
This cannot repair the original screen or estimate cold latency.
