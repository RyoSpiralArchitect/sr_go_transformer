# Adaptive Llama Gate/Up on Apple M4

**B** assigns 64 paired tiles to each of four lanes. **H** assigns 48 per lane and distributes the last quarter from a shared cursor. **S** starts with the fixed B assignment. At tile 48, the owner reserves the remaining 16 unless another lane has already taken the last eight. Only a lane that finished all 64 of its own tiles may help one peer. The atomic state for each tail is reset before dispatch. There is one join and no polling loop. The checkpoint and claim operations still cost time even when no work moves.

This is a progress test. A peer that has not reserved its tail is eligible even if it has nearly finished tile 48. A peer delayed after reserving the tail cannot be helped. See the [implementation](handoff.go.txt) and [frozen criteria](protocol.md).

## Ordinary timing

**Hold S.** The typical step stayed within 1% of both references. The maximum failed the criteria against both, and total time missed the 1% tolerance against H.

We ran Llama 3.2 3B with Q4-mixed weights, a single 1,024-token FP16 KV prefix and four workers on Apple M4. The second set used fresh processes in reversed launch and execution order. For each of the 24 mixed triplets, divide S by its reference for each seven-step statistic. The table reports the median of those ratios as a percentage change. Negative values favor S.

| S compared with | Median step | Seven-step total | Maximum step | Maximum wins |
| --- | ---: | ---: | ---: | ---: |
| Fixed B | −0.37% | −0.03% | −1.62% | 13/24 |
| Hybrid H | +0.27% | +1.09% | +1.03% | 8/24 |

Against B, maximum time rose 0.48% in the first set and fell 2.50% in the second. The pooled result missed both the 2% reduction and the 16-win minimum. Against H, maxima were slower in both sets.

| Arm | Largest single step in mixed triplets | Steps over 100 ms |
| --- | ---: | ---: |
| Fixed B | 121.60 ms | 78/168 |
| Hybrid H | 129.58 ms | 85/168 |
| Adaptive S | 134.23 ms | 78/168 |

The largest single observation was slower with S. Six same-arm controls ranged from 0.8403 to 1.1511 for the second/first total. Even B crossed 100 ms 78 times, versus zero in the earlier [hybrid study](../hybrid/README.md). These runs have different latency distributions. Use the concurrent controls within this study and avoid pooling timings across studies. This short panel cannot establish a service-level p99.

All six power checks reported battery. Memory checks stayed above 30% free with zero swap-outs. All 90 ordinary and 13 diagnostic replays matched the reference logit digests, greedy IDs, cursors and KV. Warmups and same-arm controls were excluded from the paired ratios.

## Handoff witness

In the separate W build, 46 of 84 measured steps had at least one handoff. Helpers took 526 eight-tile chunks across 465 of 2,352 Gate/Up calls (19.77%). They moved 4,208 of 602,112 paired tiles (0.70%). The other 1,887 calls retained their fixed assignments. These counts establish that the path activates during inference. They cannot identify which ordinary timed steps benefited. W timings are excluded.

## Reproduce

Replay the archived [forward](forward.jsonl), [reverse](reverse.jsonl) and [witness](witness.jsonl) runs from the repository root without weights. The [derived results](result.json) include all matched statistics, same-arm controls and source and data digests.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/adaptive/evaluate.py"
python3 -B -S -m unittest discover -s "$D"
~~~

For a fresh M4 run, follow the [parent preparation](../README.md) through snapshot verification, using a fresh private OUT directory. Use the same Go toolchain including gofmt and keep power stable. The builder compiles only temporary copies. The synthetic test finishes one lane before its neighbor starts and checks that only the final eight tiles were computed for that neighbor. It also runs the regular parallel callback against separate Gate and Up projections under the race detector.

~~~sh
python3 -B -S "$D/hybrid/hybrid_panel.py" "$OUT"
python3 -B -S "$D/adaptive/adaptive_panel.py" "$OUT"
python3 -B -S "$D/adaptive/check.py"
python3 -B -S "$D/adaptive/adaptive_panel.py" "$OUT" --model "$LLAMA_SNAPSHOT"
python3 -B -S -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from adaptive.evaluate import score; print(score(Path(sys.argv[2])))' "$D" "$OUT"
~~~
