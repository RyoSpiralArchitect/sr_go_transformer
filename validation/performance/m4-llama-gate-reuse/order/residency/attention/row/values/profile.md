# Does the value kernel change wake or join behavior?

An independent diagnostic check for N and A uses the existing
[one-resident trace and job clock design](../waits/one.md).
The fixed-parent decision and every observation in it remain
unchanged. Neither diagnostic contributes to the speed decision.
This comparison asks whether the last finisher spends less time
inside attention and whether a change in group count could
explain the result.

Use one separate process per diagnostic. First use the three-arm
executable with Go tracing, then a different executable with
per-job clocks and no Go tracing. Use four workers and exactly
one copy of the model, with the same power, free memory, storage,
load holds and output guards. For each of the 1,024-token parents,
dual then single, warm with NA and retain AN, NA, AN and NA.
In each process this gives 20 replays of seven forwards, including
warmups. Keep all replays and any interruptions.

Require 141 groups per dual forward in both arms and 113 per
single. Check complete task and work sequences in the clock run.
Check the wake and completion accounting in the scheduler trace
against a second event reduction. Report time with a runnable
worker inside the 28 layers, wake counts including the vocabulary
projection, owner runnable time following joins and the last
finisher's entry, work and join intervals. Within the work sum,
report attention separately for the dual cell. Keep wall time
distinct from CPU time. The entry and work intervals can include
time off CPU. Compare only within a diagnostic.
