# Two passes after one model load

The [second attempt](interrupted-2/journal.jsonl) reached the first
128-token parent. Swap-outs increased from 349,824 to 389,628 during
the load and to 421,740 at the first subsequent check. The guard
stopped the process before any forward. The earlier AC interruption
in its [preflight](interrupted-2/settle.jsonl) was outside the run.
Keep both incomplete attempts and exclude them from comparisons.

For a separate collection use a single private-heap model for both
passes. Preserve the [protocol](protocol.md) order, arms, arithmetic,
fresh executors, decision thresholds, model, input snapshots and source
hash for the entire instrumented runtime. S differs from T only in the
test fixture. Release unused Go memory with debug.FreeOSMemory before
signaling model readiness and after switching to each immutable KV
parent. Do this outside all timing regions. Start each of the six cells
with empty per-arm workspaces. Recheck the parent after every cell.
Both passes now test order and time in one process. They do not measure
restart variation.

Keep the original 60 s AC preflight with at least 50% free memory, the
30 s hold before collection, normal power, a 30% floor, and no new
swap-outs outside the recorded model load. Use a 10 s hold before each
pass. There is no between-process rest because the process stays live.
Stop and preserve a separate journal on failure. No unrelated jobs,
host settings or system caches are changed.
