# Llama 3B delay attribution on Apple M4

## Ordinary crossover

The [prespecified follow-up](protocol.md) used the original two binaries, one 1,024-token prefix and four workers. In each mixed pair we divided the candidate statistic by the baseline statistic, then took the median across pairs. A uses separate dispatch and B groups Gate and Up. All 42 ordinary replays and 17 diagnostic replays, including warmups, matched the original eight logit digests, token IDs, positions and live KV signature. No swap-outs were added. Both panels ran on battery with a low charge warning. CPU frequency and scheduling policy were uncontrolled.

| Seven-forward statistic | Median B/A | Faster B | A first | B first |
| --- | ---: | ---: | ---: | ---: |
| Total | 0.98385 | 11/16 | 0.98776 | 0.98385 |
| Median step | 0.98280 | 14/16 | 0.98280 | 0.98384 |
| Maximum step | 0.98489 | 11/16 | 0.98940 | 0.98129 |

The median-step pattern repeated. Steps above 100 ms occurred in 3/112 A and 5/112 B steps in mixed pairs. Steps above 115% of their own replay median numbered 3 and 6 respectively. Same-arm second/first total ratios ranged from 0.96865 to 1.00494. These observations leave the original hold in place. They do not establish a lower tail risk.

## Diagnostic B

In a separate instrumented binary, one of 112 measured steps exceeded 100 ms. In replay 8, step 4 took 103.879 ms versus 82.958 ms for the median step (step 3). For each of 197 joined dispatches we selected the job whose callback ended last. The components below sum across dispatches. The selected job can differ between dispatches.

| Component | Change from median step |
| --- | ---: |
| Dispatch until that callback started | +0.580 ms |
| Inside that callback | +20.357 ms |
| Last callback end until owner resumed | −0.014 ms |
| Outside these intervals | −0.001 ms |

Grouped Gate/Up accounted for 6.310 ms of the callback increase across 28 calls. The sum of per-dispatch differences between longest and shortest callbacks rose 18.018 ms. This spread overlaps the intervals above. The largest single dispatch grew only 0.472 ms between these steps. Process CPU time divided by elapsed time fell from 3.62 to 3.24, with 1,807 versus 1,344 involuntary switches. No GC cycles or major faults were recorded in either step.

The 128 empty joins after that replay took 0.137 ms versus 0.134 ms across the other 15 replays (median). The 64 MiB read took 0.979 ms versus 0.956 ms. The probes ran after all seven steps and cannot see transient contention inside a callback. Wall time in a callback includes descheduling. The data localize one delay without identifying its cause. Per-thread CPU time during the slower jobs would help distinguish time off CPU from work on CPU.

## Replay

Run from the repository root. [Raw ordinary data](ordinary.jsonl), [diagnostic data](diagnostic.jsonl) and [derived values](result.json) include all pairs and all step timings.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/tail/score.py"
python3 -B -S -m unittest discover -s "$D"
~~~

For fresh measurement, use the [parent instructions](../README.md) through snapshot verification. Require the original A/B manifests and a new output directory. The optional builder hook instruments a temporary source copy. Use the same Go toolchain for gofmt.

~~~sh
python3 -B -S "$D/tail/panel.py" ordinary "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/tail/build.py" "$OUT"
python3 -B -S "$D/tail/panel.py" diagnostic "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); import score; print(score.score(Path(sys.argv[2])))' "$D/tail" "$OUT"
~~~
