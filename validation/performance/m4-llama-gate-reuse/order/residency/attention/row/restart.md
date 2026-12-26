# Restart after the first memory guard

The first [journal](interrupted/journal.jsonl.gz) stopped on the 35th
replay. Swap-outs rose from 346,312 to 349,824 with 35% free memory.
This system-wide counter cannot identify the cause. The last sample
passed the output and dispatch checks on replay, but the swap check
failed. Retain the entire journal and exclude it from the performance
analysis, including its completed short control.

Leave other workloads alone. Start a fresh collection after the
[original preflight](../../restart.py) and repeat the complete protocol
from the first cell, using the same T executable, model, KV snapshots,
order, thresholds and resident lifetimes. Avoid launching a large
model while the host is busy with other builds. No changes to host
policies or system caches.
