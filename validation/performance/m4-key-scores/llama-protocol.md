# Llama 3.2 3B restart on M4

Use the local snapshot, identified by file hashes, with Q4-mixed weights, FP16 KV and four workers. Profile seven post-prefill forwards at 128 and 1,024 tokens with one and two sessions and verify stage replay against ordinary logits, token IDs and KV.

In the same resident, compare one joined Gate/Up projection against separate dispatch in the single-session case. Each lane handles 64 output tiles from each matrix. Use four mixed pairs ordered AB, BA, BA, AB per prefix, with fresh forks of the same KV. Require exact outputs, 196 dispatches for the candidate, paired median B/A at most 0.98, at least three faster pairs and improvement in both order medians at both lengths to advance to ordinary confirmation. This diagnostic alone cannot select a new production default.
