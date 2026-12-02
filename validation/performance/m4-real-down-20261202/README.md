# Packed load width on real Llama Down inputs

The wider load missed the frozen reproducibility criteria for this projection replay. On Apple M4 with four fixed Go workers and two sessions, the median within-pair 16-byte/8-byte time ratio was **0.9978** (-0.22% time). The 16-byte kernel was faster in **14/24** pairs. Pooling the timings by width gives 185.11 ms for eight-byte reads and 185.82 ms for sixteen-byte reads per sweep of 196 Down projections. The percentage change uses the ratio within each matched pair.

| Comparison | Pairs | Median time ratio (16/8) | Time change | Pairs faster at 16 bytes |
| --- | ---: | ---: | ---: | ---: |
| Both processes | 24 | 0.9978 | -0.22% | 14 |
| Process 1 | 12 | 0.9952 | -0.48% | 8 |
| Process 2 | 12 | 0.9998 | -0.02% | 6 |
| 8-byte kernel first | 12 | 0.9952 | -0.48% | 8 |
| 16-byte kernel first | 12 | 0.9997 | -0.03% | 6 |

Within the eight same-width control pairs, the median absolute second/first change was **1.45%**. The median signed position ratios were 0.9932 at 8 bytes and 1.0138 at 16 bytes. Across the 24 different-width pairs the time ratio ranged from 0.9830 to 1.0239. Each subprocess loaded the model independently. Every pair ran both implementations back-to-back in the same process on the same captured inputs, weights and executor. [Raw samples](events.jsonl) · [Full results](results.json)

## What was timed

The resident Llama 3.2 3B Q4-mixed model supplied two post-SwiGLU FP32 rows of 8,192 elements to each of 28 Down projections. We captured seven decode steps after a 128-token prompt per session using FP16 KV, and retained the loaded packed weight and scale arrays for each layer. Each sweep replayed all 196 positions in their original order. The two output buffers followed the position in the pair, with the starting load width balanced within each process. The timed interval includes the projection dispatcher, four Go workers, arithmetic and writes of both 3,072-element output rows. The warm-up order, controls and decision rule were fixed before acquisition. [Frozen design](DESIGN.md)

Both captures reproduced the previous model signatures for the full Down inputs and outputs, logits, live KV and greedy token IDs. All 28 packed weight and scale hashes matched across reloads and at the end of each run. Each counted warm sweep reached the requested native kernel 301,056 times. Every measured sweep matched the full live output hash after both timers stopped. The 24 different-width pairs and eight controls together recorded 0 GC cycles in their measured pair intervals. The largest pair reported 0 allocations and 0 allocated bytes. Minimum sampled host free memory was 73%, with 0 new swapouts. The two end-of-process RSS readings were 2,200 and 2,202 MiB.

| Prespecified check | Outcome |
| --- | --- |
| Median improvement ≥0.5% | Miss |
| At least 18 of 24 faster pairs | Miss |
| Lower median in both processes | Pass |
| Lower median in both orders | Pass |
| Improvement exceeds same-width variation | Miss |

The captured replay establishes a projection result for this M4 and corpus. The preceding ordinary decode trial measured the complete model and retained the released eight-byte implementation. [Ordinary decode trial](../m4-q4-down-20261202/)

## Reproduce

Run from a full checkout containing the commits in [protocol.json](protocol.json) with native Go 1.27.1 on PATH. Set `LLAMA_SNAPSHOT` to the local mlx-community/Llama-3.2-3B-bf16 snapshot at revision `60a99aaf43164077157d64bf909b7b61143c6a6d`. The build command consumes the previous study’s B fixture. In each process, `warm` specifies the counted kernel order and the direct warm-up uses the reverse order. The runner verifies every required model file against the prior snapshot manifest and uses symlinks for staging. Weights and activation values stay local. The journal records hashes, durations and process information.

```sh
v=validation/performance/m4-real-down-20261202
out=$(mktemp -d)
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/parent"
python3 -B -S "$v/experiment.py" build "$out/parent/B" "$out/build"
python3 -B -S "$v/experiment.py" run "$LLAMA_SNAPSHOT" "$out/build" "$out/run"
python3 -B -S "$v/assess_real.py" "$out/run/events.jsonl"
```

The scorer and regression tests can also replay the archived journal offline on Linux or macOS.

```sh
v=validation/performance/m4-real-down-20261202
python3 -B -S "$v/assess_real.py"
python3 -B -S -m unittest discover -s "$v"
```

[Compiled source and binary hashes](build.json) · [Capture and replay fixture](real_down_test.go.txt)
