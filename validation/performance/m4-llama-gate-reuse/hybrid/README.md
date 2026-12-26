# Hybrid Gate/Up work sharing on Apple M4

**B** splits 256 paired tiles into four fixed ranges. **C** starts each lane with eight tiles and claims the remaining 224 in chunks of eight. **H** starts each lane with 48 contiguous tiles and claims the remaining 64 in chunks of eight. Each tile covers the same 32 output rows in both matrices. A worker may claim a chunk while other workers finish their fixed ranges. This changes scheduling only in the temporary H build.

The [protocol](protocol.md) fixes the criteria, workload and order before measurement. Each attempt used two sets of three fresh processes with four workers per process, Llama 3.2 3B, Q4-mixed weights and one 1,024-token FP16 KV prefix. Only one process generated tokens at a time. Identical output checks cover every replay including warmups and same-arm controls. Timings include seven greedy forwards and exclude input preparation. The maximum is the slowest of those seven steps. This short test does not estimate a service-level p99.

## Results

**Hold the hybrid.** The [first attempt](first-attempt) began on AC, but its reverse set ended on battery. Both sets were excluded. Under the [recovery plan](recovery.md), we repeated both sets on battery with the same three binaries. Battery power was observed at all four boundaries. This comparison is descriptive. The original AC screen is incomplete.

For each of 24 mixed triplets, divide H by the reference for the given statistic, then take the median of those ratios. Negative changes favor H. Wins count strictly shorter H times.

| H compared with | Median step | Seven-step total | Maximum step | Maximum wins |
| --- | ---: | ---: | ---: | ---: |
| Fixed B | +0.25% | +0.26% | +0.27% | 9/24 |
| Dynamic C | −0.39% | −0.41% | −0.43% | 17/24 |

Both typical-step and total comparisons met the 1% tolerance. Neither maximum comparison reached a 2% reduction. H against B was nearly tied on maxima in the first launch set and 0.33% slower in the second. Against C, H was 0.49% and 0.37% faster respectively.

| Arm | Largest single step in mixed triplets | Steps over 100 ms |
| --- | ---: | ---: |
| Fixed B | 99.05 ms | 0/168 |
| Dynamic C | 96.18 ms | 0/168 |
| Hybrid H | 91.78 ms | 0/168 |

The largest individual observation favored H. That one value does not establish consistent improvement. The same-arm controls ranged from 0.9875 to 1.0004 for the second/first total. No swap-outs occurred in either attempt. Every replay in both attempts (90 each) matched the original logit digests, token IDs, positions and KV. Only the 72 mixed replays in the replication entered the ratios. The synthetic layer tests passed three times with the Go race detector.

The local check initially hit a Python module name collision before collection. Renaming the runner to hybrid_panel.py fixed the import.

## Reproduction

From the repository root, replay both [forward](forward.jsonl) and [reverse](reverse.jsonl) journals and verify the [saved score](result.json). No model weights are needed.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/hybrid/replay.py"
python3 -B -S -m unittest discover -s "$D"
~~~

For a fresh run, use the [parent preparation](../README.md) through snapshot verification with a private, fresh OUT directory. Use the pinned Go toolchain including gofmt on M4. Keep the original B and C build identities. The race check exercises a synthetic Llama layer with switched weights and the existing Qwen projection tests.

~~~sh
python3 -B -S "$D/ac/experiment.py" C "$OUT"
python3 -B -S "$D/hybrid/hybrid_panel.py" "$OUT"
python3 -B -S "$D/hybrid/check.py"
# Omit --battery for the original AC protocol.
python3 -B -S "$D/hybrid/hybrid_panel.py" "$OUT" --model "$LLAMA_SNAPSHOT" --battery
python3 -B -S -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from hybrid.replay import score; print(score(Path(sys.argv[2])))' "$D" "$OUT"
~~~
