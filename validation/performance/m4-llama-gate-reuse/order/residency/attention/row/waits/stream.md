# Two real Go stream consumers

Fixed KV replay leaves out request scheduling. Use the same two
direct policies as the [storage control](direct.md), one private
model at a time, loading Z, the candidate twice, then Z again.
Use fresh processes, actual Engine.Stream callers and one persistent
actor per block. There are no arm selectors or internal job clocks.
Keep the M4 and four Go Ps, native Q4-mixed, FP16 KV and AC and
memory checks. Use 1,152 context slots and a 1 GiB total KV budget
including a 112 MiB prefix cache. Enable exact partial-page prefix
reuse, two active sessions, four workers and a prefill chunk of 64.

Reconstruct the [1,024-token prompt](../../confirm/cli/config.json).
Replace only the final padding word with "sugar" for prompt B. Check
the exact 1,023-token common prefix. Fill the cache once with A,
outside timing. Use the normal tokenizer, admission, streaming and
release paths. No snapshot injection or network. Eight greedy tokens
at temperature zero with repeat penalty one. Require matching event and
completion IDs, repeatable completion digests for each prompt in both
policies, one consumed prompt token and 1,023 reused tokens per stream.
Verify that admission slots and reservations are released. Record
memory separately from response times.

Send A, B and AB once each to exercise both shapes, then two blocks
of A, AB, BA, B, BA, AB per process. Reverse the measured order for
the second and fourth processes. All calls within a pulse wait at one
start signal. Arrival order inside the actor is free to vary. Keep every
pulse, label the first three separately and report CPU and I/O counts.
Given one token per request per tick, the number of paired ticks is
the generated token count less total ticks. Allow staggered admission.
Report first-event time, later gaps, the last stream to finish and
time through Wait and Released. These include client goroutine
scheduling and tokenizer costs. Preserve token hashes and times only.

This is a functional overlap probe with descriptive latency. Process
order, background work and the prefix cache differ from fixed replay.
It cannot rescue an inconclusive timing result or establish a service
SLO. Retain any interrupted process separately.
