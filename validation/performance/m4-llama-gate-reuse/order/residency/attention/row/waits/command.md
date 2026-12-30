# Offline command check

Build the separately exported two-session candidate against the pinned
main package, with no switches, routing probes or instrumentation.
Use the same [local CLI configuration](../../confirm/cli/config.json)
and one fixed 1,024-token prompt. Compare the entire JSON completion
of 64 greedy tokens with the saved main response byte for byte.
Record the first eight token IDs as a digest, and check this digest
against prompt A in the independent two-stream test. The complete
response stays private.

Use the same AC, memory, swap and [load preflight](headroom.md).
Sample host counters every two seconds during the command. Report
end-to-end peak RSS separately from retained workspace and KV storage.
Whole-process counters include startup, prefill, tokenization and
weights. They cannot establish a latency or memory delta. This is a
single-session regression check and cannot establish general quality.
