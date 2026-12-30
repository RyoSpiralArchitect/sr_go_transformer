# Llama 3B work sharing and thread CPU time on AC power

**Keep the existing hold.** Dynamic sharing reduced the median total but missed three conditions in the [prespecified screen](protocol.md). The slowest step took longer, the number of steps above 100 ms increased and the total improved in 11 of the required 12 pairs out of 16.

## Ordinary runs

Apple M4, four workers, Q4-mixed weights, one 1,024-token FP16 KV prefix. A dispatches Gate and Up separately. B assigns fixed ranges and joins once. C starts four paired eight-tile chunks and uses an atomic cursor for the remaining chunks. Each tile covers 32 outputs in each matrix. The C implementation exists only in the temporary comparison build.

Each cell shows the median paired change and faster pairs. Negative time changes are faster.

| Comparison | Seven-forward total | Median step | Maximum step | Steps above 100 ms |
| --- | ---: | ---: | ---: | ---: |
| [B relative to A](ordinary.jsonl) | −0.82%, 14/16 | −0.93%, 15/16 | −1.57%, 13/16 | 36 → 27 of 112 |
| [C relative to B](sharing.jsonl) | −4.84%, 11/16 | −5.86%, 12/16 | +2.34%, 7/16 | 85 → 90 of 112 |

The median-step improvement in B repeated in both measurement orders. For C the maximum-step ratio was 1.0969 with B first and 0.9410 with C first. The B/B second-to-first ratios in the sharing panel were 0.9247 and 1.1216. B itself exceeded 100 ms much more frequently in the second panel. Compare within panels only. Differences between runs cannot identify a power or thermal effect.

## Worker diagnostics

[Separate locked-thread runs](cpu.jsonl) measured each worker's thread CPU clock around its grouped callback, using a temporary cgo package. Ordinary runs use neither cgo clocks nor thread locking. Worker IDs refer to Go executor workers. Locking a goroutine to an OS thread does not assign a physical core.

For each of 28 Gate/Up dispatches per step, select the last callback to finish. Sum its wall and CPU intervals, then compare the slowest step in each replay with the median-duration step. The residual is wall time minus thread CPU time and includes clock overhead. The columns below are independent medians of eight differences.

| Variant | Step Δ | Gate/Up wall Δ | Gate/Up CPU Δ | Residual Δ | Steps above 100 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| X, fixed | 4.137 ms | 2.003 ms | 1.997 ms | 0.064 ms | 6/56 |
| Y, dynamic | 7.166 ms | 1.767 ms | 1.508 ms | 0.202 ms | 7/56 |

In the largest fixed delay (replay 4), 9.185 ms of the 9.567 ms Gate/Up increase accrued as thread CPU time. The whole step increased by 29.684 ms. The counters cover only grouped callbacks. CPU time can include on-core memory stalls, so they cannot identify cache misses or bandwidth saturation. In 53 of 56 measured dynamic steps workers processed unequal numbers of tiles. The per-worker totals and all replay deltas are in [result.json](result.json).

All 102 replays including warmups matched the previous logit hashes, IDs, final positions and KV. AC power was observed at both ends of each panel. The archived power records contain the source line only. No additional swap-outs were observed. The first attempt to compile the CPU probes placed cgo alongside Go assembly and failed before measurement. Isolating the clock in its own temporary package resolved it. All three overlays passed separate race-enabled projection tests.

## Reproduction

From the repository root, replay without model weights.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/ac/measurements.py"
python3 -B -S -m unittest discover -s "$D"
~~~

For new runs, use the [parent preparation](../README.md) through snapshot verification in a fresh OUT directory. The A/B manifests must match the archived builds. Use the pinned Go and gofmt on Apple M4, with the Apple command line tools for thread clocks. Keep the output directory private.

~~~sh
python3 -B -S "$D/ac/experiment.py" ordinary "$OUT" --model "$LLAMA_SNAPSHOT"
for arm in C X Y; do python3 -B -S "$D/ac/experiment.py" "$arm" "$OUT"; done
python3 -B -S "$D/ac/experiment.py" sharing "$OUT" --model "$LLAMA_SNAPSHOT"
python3 -B -S "$D/ac/experiment.py" cpu "$OUT" --model "$LLAMA_SNAPSHOT"
python3 -B -S "$D/ac/check_overlay.py"
python3 -B -S -c 'import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import measurements; print(measurements.score(Path(sys.argv[2])))' "$D/ac" "$OUT"
~~~
