# Load order with both binaries fixed

In the [F/B run](pair/result.json) all 13 major faults were in F,
loaded first. In the [Z/F run](static/result.json) all 11 were in Z,
again loaded first. The candidates differ between those runs.
Freeze the F and Z binaries, their roles in the schedule, parent
order, seven steps, all inputs, storage layout, AC and memory
guards. Change only the order of the two model loads. F now loads
first and creates the mapping. Z loads second. The first replay
in the first pass remains F. Run this control once after preflight
and keep a separate record even if it is interrupted.

If the concentration follows loading, F should record more major
faults than Z. If it stays with the same executable as in Z/F, Z
should have more. Equal counts are inconclusive. Record block inputs
independently. Count all warmups, mixed pairs and same-arm repeats
separately, retain every observation, and locate the maximum target
step per arm in mixed pairs, including the other arm's corresponding
step, CPU time and I/O. Report median changes and both passes for
context. No pooling with the first study, no change to the original
decisions, and no new candidate selection or release test. This
single reversal also changes which model owns file creation and
which spends longer idle. It cannot identify either mechanism or
separate them from a change in host conditions.
