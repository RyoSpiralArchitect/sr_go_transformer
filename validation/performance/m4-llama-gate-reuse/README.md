# Llama 3.2 3B Gate/Up callback reuse on Apple M4

This follow-up to [the closure experiment](../m4-key-scores/README.md) compares two separate binaries with the same local model, Q4-mixed weights, FP16 KV and four workers. The candidate reuses a workspace callback to distribute Gate and Up in one join. Each worker computes 64 tiles of 32 outputs per matrix. The new Llama dispatch requires one input row and an attention length of 1,024–2,047.

See the [prespecified criteria](protocol.md) and [candidate revision](candidate.txt). The two controls cover short singleton decode and two simultaneous sessions. This screen times only the seven greedy forwards from the stored prefix. Input preparation was interrupted by a power change. Its elapsed times are retained for provenance and excluded from speed comparisons.

## Reproduce

Use a full checkout containing both revisions, Go 1.27.1 on Apple M4, and the snapshot matching the [file hashes](../m4-key-scores/llama/result.json). Set LLAMA_SNAPSHOT to its local directory. Keep OUT outside the checkout. This directory contains model-derived data and should remain private.

~~~sh
D=validation/performance/m4-llama-gate-reuse
OUT=$(mktemp -d)
python3 -B -S "$D/resident.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/verify_snapshot.py" "$OUT"
python3 -B -S "$D/compare.py" "$OUT" --model "$LLAMA_SNAPSHOT"
python3 -B -S "$D/compare.py" "$OUT"
python3 -B -S -m unittest discover -s "$D"
~~~

The builder resumes from verified completed exports. The standalone snapshot check reconstructs the live KV digest in token order, checks the first logits and compares greedy IDs with the earlier run. It requires neither model weights nor a running Go process.

Collection checks for at least 30% free memory and stable swap-out counters before loading the models and again before warmup. A new swap-out or a drop below the threshold during replay invalidates the comparison. Preserve any partial journal and use a fresh output directory for a new run.
