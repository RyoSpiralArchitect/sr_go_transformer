# Late decode latency on AC power, Apple M4

## Findings

**A shared slowdown occurred in the last set on AC.** The full early/late recurrence criterion failed. Only H exceeded the 15% threshold, B did not slow in both launch directions, and S was absent during the final set. This design cannot tell us whether S would have helped then.

Each cell shows the median forward time in ms and the number of steps above 100 ms out of 42 measured steps per resident. Rows are chronological. Warmups and same-arm controls are excluded.

| Launch order | Fixed B | Hybrid H | Adaptive S | Diagnostic D |
| --- | ---: | ---: | ---: | ---: |
| BHD | 83.88 / 0 | 82.85 / 0 | — | 85.52 / 0 |
| DSB | 81.42 / 0 | — | 81.81 / 0 | 84.39 / 1 |
| BSD | 82.20 / 0 | — | 82.18 / 0 | 84.27 / 0 |
| DHB | 111.03 / 31 | 107.33 / 27 | — | 115.19 / 32 |

Median changes from the first half to the second half were +3.99% for B, +29.55% for H, +0.46% for S and +3.03% for D. In DHB, the first measured triplet was fast. The slowdown appeared partway through the second and persisted across all three execution positions. D had also launched first in DSB without sustained slowing. Neither battery use nor a particular position in a triplet was required for this episode.

All 100 replays including controls and warmups matched the baseline logits, IDs, positions and KV signature. All 112 environment samples reported AC, normal power mode, at least 39% memory free and zero swap-outs. The 72 mixed replays contributed 504 timed steps. None of these results changes production behavior.

## Design

The [protocol](protocol.md) sets a 15% median increase as the threshold for the large, shared shift seen in the [earlier battery panel](../adaptive/README.md). This is a recurrence check. The battery and AC runs took place at different times and under different schedules.

We reused the three ordinary Llama 3.2 3B binaries **B** (fixed), **H** (shared last quarter) and **S** (adaptive) and the same 1,024-token FP16 KV snapshot with Q4-mixed weights and four workers. **D** has the same fixed partition as B with additional clocks. In each fresh set, one resident at a time runs seven greedy forwards. Three residents limit memory use. B and D appear throughout. H and S alternate as the third comparator and have half as many samples. Every set includes each execution permutation once. This balances execution positions even when the order of process launches changes. The third arm and launch direction are coupled within a half.

## Clock accounting

For each dispatch in D, the [probe](path.go.txt) records all callbacks and selects the one whose measured end was latest. Start includes work by other callbacks before the selected one starts. Residual is elapsed callback time minus thread CPU time. It includes clock overhead and may include time descheduled. Join covers the remaining time until the caller receives all completions. Outside covers everything else in the forward, including serial work and probe bookkeeping. AllCPU counts concurrent callbacks and is excluded from the elapsed sum. Worker goroutines stay on their OS threads, with no physical core affinity. Thread CPU time includes on-core stalls. D cannot directly explain individual steps in B, H or S.

Every measured D step covered 28 Gate/Up and 169 other dispatches with four jobs each. The table uses mean times in ms for 84 steps per half. Rounding may affect sums.

| Component | Early | Late | Change |
| --- | ---: | ---: | ---: |
| Until selected callback starts | 3.147 | 3.246 | +0.098 |
| Selected Gate/Up CPU | 24.969 | 28.900 | +3.931 |
| Other selected CPU | 53.917 | 60.929 | +7.012 |
| Callback residual | 0.812 | 1.581 | +0.769 |
| Join | 0.655 | 0.715 | +0.059 |
| Outside | 1.729 | 1.782 | +0.053 |
| Whole forward | 85.230 | 97.152 | +11.922 |

The selected callbacks accumulated 10.942 ms more CPU time, or 91.8% of the observed mean increase in D. This is an accounting result for D. The prespecified tracking criterion failed, so the cause of the earlier battery slowdown remains open.

### Exploratory checks

For each dispatch, subtract the four jobs’ mean CPU time from the CPU time of the last finisher. Sum across a step and average within sets. This gap was 4.34, 3.81, 4.03 and 18.19 ms in chronological order. From BSD to DHB the four-job average rose from 74.90 to 82.54 ms while the last finisher rose from 78.93 to 100.73 ms. The final set shows uneven CPU costs across jobs as well as a higher average. The data do not identify particular workers, core types, clock rates or memory stalls.

The slowest mixed diagnostic step was 120.41 ms. Its extra 3.45 ms relative to the other six steps of its replay included 3.32 ms of additional selected CPU. The eight same-arm total ratios ranged from 0.979 to 1.374. A separate 183.24 ms outlier in the first set’s D/D control spent 53.44 ms before the selected callbacks started and 12.37 ms in callback residuals. Individual spikes can differ from sustained slow periods.

## Reproduction

Replay the [journal](ac.jsonl) and verify the [result](result.json) offline from the repository root.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/crossover/analyze.py" | cmp - "$D/crossover/result.json"
python3 -B -S -m unittest discover -s "$D"
~~~

For new measurements, follow the [parent instructions](../README.md) through snapshot verification in a fresh private OUT. Use the pinned Go toolchain, Darwin arm64, and Apple command line tools for the temporary cgo clock. Keep the M4 on AC with low power mode off. The first preparation check used different fixture shapes for the diagnostic and race test. A subsequent check failed binary comparison because it omitted an existing test source. Both stopped before timing. The final builder runs the race test on the staged fixture, restores the original source, and produced a byte-identical binary to the initial diagnostic build.

~~~sh
python3 -B -S "$D/hybrid/hybrid_panel.py" "$OUT"
python3 -B -S "$D/adaptive/adaptive_panel.py" "$OUT"
python3 -B -S "$D/crossover/build.py" "$OUT"
python3 -B -S "$D/crossover/panel.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/crossover/analyze.py" "$OUT"
~~~
