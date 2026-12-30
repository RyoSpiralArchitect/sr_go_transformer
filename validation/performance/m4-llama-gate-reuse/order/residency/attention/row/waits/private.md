# Does the wait reduction survive the ordinary model layout?

The [mapped S comparison](confirm.md) recorded nine major faults
on Z during the six readiness calls. The guard has already failed.
Do not rerun it. Test the specific storage confound in a separate
experiment using the Go heap layout of the CLI and the server.
One additional pair of private model copies is needed only during
a test. A deployed engine still uses a single model for both clients.

Build Z and S once, disabling the test-only replacement of packed
Q4 values with a shared file mapping. Leave both Go runtimes, the
CPU and I/O sampler and every other test source unchanged. Check
the production hashes against the mapped binaries and require
identical private test fixtures. No policy selector, job clocks,
tracing or changes to the runtime. Load one fresh pair in ZS order,
then, after the first pair exits, a second pair in SZ order. Reverse
only model load order. Keep the full [confirmation schedule](confirm.md),
all six readiness calls, 108 scheduled replays, consumer order,
logit and KV checks, and all 18 parent checks per pair. Require the
same steady AC, storage, load, memory and swap checks throughout.
Before each private experiment additionally require at least 60%
free memory at preflight and 48% after the first load. Stop the
private experiment if either guard fails. Do not retain both
pairs simultaneously. Do not repeat a completed arm order.

Score both runs separately, retaining the zero-I/O requirement
including readiness and the original elapsed, direction, tail, CPU
and single limits. Require both runs to pass for a positive private
comparison. Never pool them to meet a threshold or use this result
to change the mapped decision. Storage, load order and run time
can all matter. Changes among these runs cannot on their own
attribute an individual fault or prove a scheduling mechanism.
