# Direct build and end-to-end check

For the selected memory candidate, export a direct patch against
`8d8f0c73`, apply it to a clean tree and compare the resulting Go
source to the generated source. Use the normal uninstrumented,
CGO-disabled CLI with the original Go toolchain. Verify the SHA-256
of the model files, prompt and executable and the exact prompt token
digest before generation.

Use the [previous 1,024-token input and flags](../confirm/cli/config.json)
and the M response retained from the [main invocation](../confirm/cli/interrupted/journal.jsonl).
Compare all bytes of the JSON, including text, token IDs, counts
and finish reason. Require 64 tokens and the previously recorded
main digest. Keep raw completions and paths local. No comparison of
cold wall times across dates.

Run one model at a time after a fresh 60 s AC preflight with at least
50% free memory, normal power, and unchanged swap-outs. Keep the 30%
minimum and stable swap counter throughout the invocation. Preserve any
guard interruption. This check is independent of the timing screen.
