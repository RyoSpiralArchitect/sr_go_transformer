# Scheduler check on the selected placement

After [Y](Y/result.json) selected S, use that exact executable with
the Go test trace enabled. Use the same one-pass schedule as R and V
with the arms in [X and Y](ladder.md). Require the X/Y stable host
window. Run dual then single at 1,024. Trace one warm rotation and
four measured rotations of seven consecutive forwards per arm and
cell. Verify the 40 replays and both parent checks.

Apply the same [trace reduction](reference.md) to actual channel
wakes, owner waits and runnable delays after wakes or preemptions.
Compare S to Z and to P in this one trace. S should require fewer
wakes than Z and about the same number as P. Report the observed
delay distributions and overlap. Never add worker delay to an
owner interval. This observation is independent of the job clocks
in X and cannot rank elapsed performance or select a binary.
