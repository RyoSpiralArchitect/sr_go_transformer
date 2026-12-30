# Power change in the first two-load attempt

The [third journal](interrupted-3/journal.jsonl.gz) stopped on the 47th replay of G2. The first 60 T1, 60 T2 and 60 G1 samples were on AC. The final G2 sample recorded battery power. Swap-outs stayed at 36,380 through that check. Exclude the entire journal from the estimates, including the finished ordinary passes.

After AC returns repeat the full [two-load schedule](paired-loads.md) with the same executables, preflight, guards, order, model and snapshots in another empty directory. Use a separate process and preflight for each trace.
