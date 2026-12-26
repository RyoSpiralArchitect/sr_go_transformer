# First collection stopped before T2 warmup

The [interrupted journal](interrupted/journal.jsonl.gz) contains all 60 G1 and 60 T1 samples. T2 began loading with 48% free memory and 0 swap-outs. Its ready sample recorded 34% and 16 swap-outs. The first subsequent hold recorded 33% and 17,020, violating the guard. No T2 or G2 observations were taken. Preserve the [preflight](interrupted/settle.jsonl) and the entire interrupted sequence, excluded from all paired estimates.

Restart the **entire** schedule with the same two binary hashes, model, KV, ordering, clocks, guards and decision rules. For this restart require at least 50% free memory throughout the 60-second preflight before beginning the standard holds. Do not select or transfer earlier samples. Stop again on guard failure.
