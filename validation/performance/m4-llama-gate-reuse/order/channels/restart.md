# Pre-decode guard stop

The [first attempt](preflight.jsonl) stopped at the first two-second check after loading G1. The host swap-out count changed from 204,464 before loading to 314,092 on load and 319,540 at the first stabilization check. Free memory read 36% at both post-load samples. No warmup, diagnostic comparison or timing ran.

Keep this whole attempt. For the next launch, wait outside the panel for at least 60 seconds with no additional swap-outs, stable AC, low power off and at least 43% free memory. Then restart G1, T1, T2, G2 from the beginning with the same binaries, schedules and original in-panel guards. Do not select or merge samples across attempts. If the run stops again, retain its journal before deciding whether another complete run is feasible.
