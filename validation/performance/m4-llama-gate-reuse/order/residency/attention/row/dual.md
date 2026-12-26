# Isolating the two-session attention control

The [independent binaries](pair/result.json) missed the two-session
limit. Neither used the one-row handoff here. Both used the same
two-row projections, but B also changed the three-head shared KV
function reached by ordinary two-session attention. Test that
specific difference in isolation. Keep the failed full-model result.

Use one binary with the B runtime and test-only copies of F's
unmodified shared KV range and reduction with distinct names.
Use one blocking four-worker executor, identical jobs, the same
workspaces and the same two immutable FP16 histories. Prepare layer
zero from the trained model and all seven input ID pairs of the dual
replay, using Q8 embedding rows, RMSNorm, native two-row Q4 projections
and RoPE. Compare each output bit to separate per-head attention.
Check the parent hash and first logits, then check the prepared
tensors and the live cache again after all measurements.

Use the [direct target schedule](pair.md) for this secondary diagnostic.
Each block traverses all seven lengths 16 times. Record wall time,
process CPU, major faults and block inputs per block. Run 24 mixed
pairs, eight same-code pairs and two warmup pairs across two passes.
Use the same AC, normal power, free memory and swap guards as the
[boundary check](edges.md). Report within-pair changes, wins, both
passes, both orders and same-code variation. A consistent large
penalty should show up in both passes and orders and in CPU time.
Keep all outcomes. These warm layer measurements cannot confirm a
full-model regression, qualify a build or change the prior decision.
