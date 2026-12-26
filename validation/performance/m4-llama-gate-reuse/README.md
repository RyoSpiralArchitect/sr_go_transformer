# Llama 3.2 3B Gate/Up callback reuse on Apple M4

This follow-up to [the closure experiment](../m4-key-scores/README.md) compares two separate binaries with the same local model, Q4-mixed weights, FP16 KV and four workers. The candidate reuses a workspace callback to distribute Gate and Up in one join. Each worker computes 64 tiles of 32 outputs per matrix. The new Llama dispatch requires one input row and an attention length of 1,024–2,047.

See the [prespecified criteria](protocol.md) and [candidate revision](candidate.txt). The two controls cover short singleton decode and two simultaneous sessions. This screen times only the seven greedy forwards from the stored prefix. Input preparation was interrupted by a power change. Its elapsed times are retained for provenance and excluded from speed comparisons.

## Result

**Retain the baseline.** The target won 7/8 pairs and improved in both orders, but its median reduction of 0.62% fell short of the required 2%. The two controls passed their 5% regression limits. The screen stopped before end-to-end confirmation.

| Prefix | Sessions | Median paired B/A for seven forwards | Faster B pairs |
| ---: | ---: | ---: | ---: |
| 128 | 1 | 1.00526 | 1/4 |
| 1,024 | 1 | 0.99382 | 7/8 |
| 1,024 | 2 | 1.00047 | 2/4 |

The target medians were 0.99692 in AB order and 0.99088 in BA order. In the same-binary controls, the second A took 1.67% longer and the second B took 19.12% less time. The first B of that pair moved from 112.54 ms at step one to 82.75 ms at step seven. All samples are retained. The source of this variation is unresolved.

All 42 replays including warmups agreed within each condition on every logit digest, generated token ID, final position and KV digest and size. The token IDs and final KV also matched the earlier witnesses. The host ran on battery with low power mode off at both checks. The first preflight had stopped during active swapping. In this completed run the memory readings were 82% free throughout, with no additional swap-outs.

Replay the [journal](journal.jsonl) and compare with [the saved score](result.json) without model files.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/compare.py" "$D"
python3 -B -S -m unittest discover -s "$D"
~~~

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

See the [singleton latency follow-up](tail/README.md) for the reversed-order crossover and separate worker timing diagnostics.

The [AC power follow-up](ac/README.md) tests work sharing and compares thread CPU time with elapsed time.

The [hybrid comparison](hybrid/README.md) tests a fixed prefix and a shared final quarter of the work in one balanced three-way run.

The [adaptive comparison](adaptive/README.md) lets a finished worker take eight tiles from a peer that has yet to reserve its tail.

The [AC launch crossover](crossover/README.md) tracks the late slowdown with worker clocks across all executor dispatches.

The [worker study](workers/README.md) visualizes CPU time by executor worker and output range and compares a speed-dependent unequal split with two equal controls.

The [send-order crossover](order/README.md) separates physical output ranges from queue positions and tests both direct caller participation and a fixed one-tile adjustment.

The [channel study](order/channels/README.md) compares shared and per-worker delivery at fixed work and checks the start delays against Go scheduler events.

The [wakeup study](order/residency/README.md) compares brief polling with QKV in one dispatch. The [attention follow-up](order/residency/attention/README.md) carries those jobs through attention and checks short and two-session controls.

The [direct comparison](order/residency/attention/confirm/README.md) passed the fixed-KV screen using a read-only mapping for packed Q4 bytes. The [single-resident comparison](order/residency/attention/confirm/solo/README.md) and [ordinary CLI timing](order/residency/attention/confirm/cli/README.md) stopped on memory guards. The handoff remains an experiment.
