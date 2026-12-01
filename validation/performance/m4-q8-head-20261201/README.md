# Apple Silicon Q8 vocabulary projection

The comparison runs the previous and candidate binaries at ordinary startup
with four Go workers, Q4-mixed weights, FP16 KV and a 128-token prefix. Each
decode replay times seven single-token forwards from an identical checkpoint.
At two sessions each forward produces two tokens. Loading, prefix preparation,
greedy selection and digesting are outside the forward timer.

## Decision rule

Assess one and two input rows independently across Llama 3.2 3B, Qwen2.5 0.5B
and GPT-2. A row count qualifies for default dispatch when every model passes
the following frozen criteria. The two waves restart both processes, reverse
load and case order, and place the two samples from each binary in balanced
positions. Each sample sums two complete decode replays.

- Both executables must reproduce the full checkpoint and decode signatures
  (logits, KV, greedy IDs, positions and capacity). Record all replays.
- In eight paired rounds, require a median candidate/reference time ratio of
  at most 0.98, at least seven faster rounds and a median below one in both
  waves. In at least six rounds both candidate samples must beat both reference
  samples. Also report the same-binary repeat ratios for each arm.
- Sample the host's free-memory percentage and swapouts through both waves.
  The floor is 30% free memory with zero new swapout pages.

[Protocol](protocol.json)
