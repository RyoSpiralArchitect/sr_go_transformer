# Fewer worker wakeups during Llama decode

## Design fixed before collection

On Apple M4 with Go 1.27.1, four workers and GOMAXPROCS 4, replay one Llama 3.2 3B Q4-mixed session with the same 1,024-token FP16 KV parent, grouped Gate/Up [candidate](../../candidate.txt), seven greedy forwards and 28 layers. Reuse a single four-worker executor throughout each replay. All variants use a shared buffered input and four completion receives per dispatch. Worker construction and teardown are outside the measured forwards. No affinity, runtime patches or additional threads at the application level.

| Arm | Receive after completion | Q, K, V |
| --- | --- | --- |
| A | Block | Three dispatches |
| W | Brief polling window | Three dispatches |
| C | Block | One dispatch |
| B | Brief polling window | One dispatch |

In W and B only three workers may poll. After acknowledging a small enough job, try a nonblocking receive in batches of 16 until the first time check at or beyond 12 µs, or 4,096 attempts, then block normally. The target is a check threshold, not a real-time guarantee. This leaves one worker on the blocking loop. Do not poll after Gate/Up (serial activation follows) or the vocabulary head (end of forward). For this fixed geometry those two have work at least 2 × 8,192 × 3,072. Never poll for the first job. Reset borrowed job references before each completion.

In C and B each lane runs 24 query tiles, eight key tiles and eight value tiles in sequence with 32 outputs per tile. Preserve all three narrow input checks to keep the arithmetic and scan counts fixed. Call the same Q4 range kernels on the same row boundaries. Join before bias, RoPE and KV writes. Require Q4 native weights, exact shapes and the existing Llama singleton gate. Keep all other kernels and the identity ordering unchanged. We expect 197 dispatches per forward with A/W and 141 with C/B. A grouped call also changes local ordering and cache behavior.

## Estimands

Use the [balanced schedule](../panel.py) mapping I,R,C,V to A,W,C,B in four fresh residents G1, T1, T2, G2. One resident at a time. Each process warms each arm once and then runs 12 balanced quartets plus one same-arm control pair per arm. Across both passes each of the 24 orders occurs once. Exclude warmups and controls from comparisons. Do not filter slow steps or combine incomplete attempts.

T has no worker probes, diagnostic timestamps or execution trace. Around each timed forward read process user and system CPU time with getrusage outside the wall clock. Report the two components, total CPU seconds for equal work and CPU time / elapsed time. The latter is average busy core equivalents, not power. Use per-quartet ratios of median step, seven-step wall total, maximum and total CPU, summarized by their medians, wins, both passes and both relative orders. Include raw throughput, worst, counts above 100 ms, allocation counters and same-arm repeats. Primary contrasts are W/A, C/A and B/A. Use B/C and B/W to check the incremental effects.

G checks dispatch shapes and job counts, records polling hits and callback entry relative to each send, and measures time through join. Summarize QKV, Gate/Up and other operations separately. A job fetched by polling and a job already buffered are distinct from an observed runtime wakeup. Use a separate Go execution trace on the same T binary with one ABCW warmup then AWCB and BCWA. Attribute worker goroutines to fresh cohorts via creation order. Count waiting → runnable transitions triggered by the owner sending jobs, subsequent runs, and intervening idle → running events for the receiving Go P. Exclude shutdown. Check counts, preserve incomplete observations and do not infer physical cores. Use only T without tracing for performance.

A path merits independent confirmation if traced worker wakeups per forward fall at least 10%, median step and total CPU ratios stay at or below 1.01, and either

- total time falls at least 1%, with at least 16/24 wins and improvements in both passes and both orders, maximum at most 1.01, or
- maximum falls at least 2% with the same win and direction checks and total time at most 1.01.

In either case require no more steps over 100 ms. Keep negative outcomes. A positive screen requires a fresh confirmation on the 1,024-token target, short and two-session controls, and a production comparison before considering integration. This screen alone cannot promote a change.

## Guards

Check source, binary, model and snapshot hashes. Require exact logit digests, IDs, positions, KV digest and size on every replay, including controls and warmups. Verify the untouched parent at exit. Use the existing 60-second preflight (AC, normal power, at least 43% free memory and no new swap-outs), then the same 30-second hold before collection and ten seconds after each load as in the [channel study](../channels/README.md). Check AC, normal power, at least 30% free memory and unchanged swap-outs outside loads throughout. Record any load-time change. Stop and retain evidence on drift. Do not change unrelated workloads.
