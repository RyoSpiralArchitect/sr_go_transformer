# Two 64-token streams in one Go engine

This is a new descriptive study of the compact N implementation.
Keep the [one-model comparison](one.md) and its decision unchanged.
Use one process, one ordinary private Llama 3.2 3B model, one
engine, four workers and the [stream settings and inputs](stream.md).
Apply the one-model preflight, admission, hold, AC and swap guards.
Preserve any interruption separately. Never replace a completed run.

Reuse both complete forward methods from the one-model comparison.
Select the method once per engine tick at one indirect call site.
Keep the selection and extra callback slots in the test only.
Before launching any clients, publish the policy on the idle
engine. Change the policy only after the previous releases. Verify
the original N runtime source after removing the actor hook and
the original Z control source against its archived digest.
Do not add timers inside the forward pass.

Prime the prefix once with A on N. Use the same [paired launch
order](service.py) as the prior HTTP study, substituting N for S
and requesting 64 greedy tokens on **every** launch, including
the two warmups. Use Engine.Stream consumers in this process.
This adds no sockets and no second model. Keep the two warmups,
16 single launches, 24 mixed dual launches and four identical-arm
dual controls. Keep the two passes, both relative policy orders,
A versus AB or BA, and a common start signal. Do not select for
simultaneous admission. Report paired ticks, I/O and controls.
Check every completion against the saved 64-token ID and text
digests, the first eight IDs against the short streams, and
completion equality across repetitions. Require the exact prefix
hits, consumed prompt tokens, release counts and memory bounds.

Primary duration runs from releasing the client goroutines to
both consumers finishing, including Wait and Released. Compare
within pairs. Report the later first, eighth and final tokens,
time from the eighth to the final token, CPU time, the median
and worst gap, and the pooled p95 of all gaps. Report per-arm
total wall time and the single control independently. This is
a check of persistence beyond seven decode steps. It cannot
qualify ordinary binaries or change the earlier decision.
