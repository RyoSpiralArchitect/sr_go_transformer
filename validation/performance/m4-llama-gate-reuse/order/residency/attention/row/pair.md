# Independent F and B executables

The [memory screen](result.json) shortlisted B. Repeat the comparison
without an arm selector, counters or per-replay worker creation. The
F executable must be the exact original [direct page build](../confirm/F.json),
including its original shared KV kernel. B must use the exact monolithic
Go source of the [direct Gate CLI](parity.md). Require identical
test-only CPU, I/O, snapshot and mapping fixtures across the binaries.
Keep separate four-worker blocking executors for the whole run.

Use the [previous crossover](../confirm/protocol.md) substituting
F for main and B for the old candidate. On Apple M4 run 24 mixed
target pairs and eight same-arm pairs plus eight mixed pairs per
bypass control, with six warmup pairs. Preserve both relative orders
in both passes. Each replay uses the original parent for seven greedy
forwards. Verify all IDs, logits and KV, including warmups, verify
all 12 parent checks, and report major faults and block inputs.

Use the [same test-only storage](../confirm/memory.md) for the
1,344 MiB of immutable Q4 values, with independent model loads
and a byte comparison before rebinding. Remove the backing file
immediately after the second mapping. Require 60 seconds of stable AC
with normal power and at least 50% free memory. Hold 30 seconds before
startup and 10 seconds after each load. Require at least 30% free
memory and zero swap-out growth throughout, including loads. Keep any
failure separate. This does not evaluate simultaneous private heaps.

Use the same slowdown limits as the single-load screen. Require
median ratios at most 1.02 for seven forwards, typical step and CPU,
1.05 for the maximum and each bypass control, and 1.03 for elapsed
in both passes and both relative orders. Treat measurable I/O in
any timed step as inconclusive. Use the stricter [direct speed
criterion](../confirm/protocol.md) separately. Neither test changes
the default runtime or estimates full-request latency.
