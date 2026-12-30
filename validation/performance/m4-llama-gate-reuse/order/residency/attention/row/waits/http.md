# Longer streams through the local HTTP server

The [independent comparison](confirm/result.json) showed 22 wins
in 24 seven-forward pairs. The largest loss started with a slowdown
in an earlier same-arm pair. Does the smaller paired duration
persist past the eighth token? This is a separate descriptive
comparison, with no change to the original decision.

Use the actual uninstrumented Z and S commands, each with a private
model. Check their executable hashes against the corresponding
64-token CLI checks. Use [the same host guards](private.md) and
the model, four workers, context, two slots, chunk, prefix, stream
buffer and KV budget of the [Go engine observation](stream.md).
Bind only to IPv4 loopback on two different ephemeral ports. Start S
then Z. Do not send measurements to both servers at the same time.
Prime each on A with one token. Check both with the eight-token AB
warmup first, in SZ order, and verify those signatures. Stop and
reap both child processes when done.

Request 64 greedy tokens from A alone and from A and B together.
Start with connected sockets and a common barrier per launch.
Read server-sent events until EOF. Verify every ID and the
concatenated text against the terminal event. Check A against the
previous 64-token CLI output and the first eight IDs of both
prompts against the short Go streams. Require the complete output
of B to repeat across arms. Retain natural EOS and its length
if it occurs on B. In that case measurements of both clients
past a given position require both to reach that position.
Do not log prompt text, generated text or token values.

Two passes, single then dual and dual then single. Each pass has
four single pairs and six dual pairs, ZS and SZ alternating, with
the order reversed on the second pass. Use AB then BA in a two-pair
rotation, reversing in the second pass. Include one duplicate pair
per arm over the dual schedule, after the third mixed pair of
each pass. Check one input token, 1,023 reused tokens per stream,
paired engine ticks and release counters. Keep all samples.
If a host guard stops a run retain it separately and do not splice.

Primary duration is the interval from the shared start to EOF on
the last client. Compare within each pair. Report both passes and
arm orders, the first and eighth events, the remaining interval
after the eighth token, token gaps and totals. Report actual
overlap and KV and workspace high-water marks separately. Transport
and client scheduling are included. Neither a release decision
nor a general latency guarantee follows from these calls.

Collect each child process's peak RSS from wait4 on exit. This
Darwin counter covers both loading and inference. It is separate
from the retained KV and workspace capacities. The peaks may occur
at different times. Do not sum them or infer a per-request cost.
