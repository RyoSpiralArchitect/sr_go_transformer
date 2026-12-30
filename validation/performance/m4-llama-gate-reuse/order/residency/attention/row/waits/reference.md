# Scheduler attribution on the existing M4 executables

The [previous comparison](../static/README.md) measured +4.35% for
two sessions. The single-row path is disabled there. Its replacement
did affect the shared attention implementation. Elapsed and process
CPU changes alone cannot identify runnable delay or barrier time.

Enable the Go 1.27.1 test trace on the exact Z and F executables,
in that order, one model resident at a time. Use 1,024 prompt tokens,
Llama 3.2 3B Q4-mixed, FP16 KV, four workers and four Go Ps. Run
two sessions then one for Z, one then two for F. At each immutable
parent replay one warmup, then three measured repeats, each with
seven greedy forwards. Verify all IDs, logits, committed positions,
KV hashes and bytes including the warmups. Verify each parent again.
Use the private read-only mapping from the previous test and unlink
it as soon as the model is ready. Retain the single executor and
workspace within each cell. Require stable AC, normal power, 50%
free memory for 60 s, hold 30 s before loading and 10 s after. Stop
on new swap-outs (including loading), less than 30% free, an identity
failure or power change. Save interrupted attempts separately.

Count actual channel sleepers that the dispatcher wakes and the
interval from runnable to running. Separately count how often a
worker wakes the owner on a completion. Separate time in the
owner's waiting and runnable states. The former can overlap useful
work. Keep runnable stalls after preemption distinct from the first
run after a wake. Count physical worker goroutines, irrespective of
job position. Identify steps from the 28 existing prefill layer
regions and the head following them. Exclude loader, idle and shutdown
events. No goroutine pinning. Go Ps do not identify physical cores.
This comparison describes traced activity and cannot rank ordinary
decode or explain the earlier sessions retrospectively.

Follow up with separate per-job timestamps and ordinary clock-free
worker builds. Test reducing multiple owner wakes per group and
eliminating intermediate barriers between independent projections.
Define the specific comparison before collecting those data.
