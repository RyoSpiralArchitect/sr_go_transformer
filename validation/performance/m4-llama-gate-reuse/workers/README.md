# Worker identity, output ranges and unequal Gate/Up splits on M4

## Worker trace on AC

![Mean job CPU time per step for four workers and four ranges](workers.svg)

The [fixed-split trace](trace.jsonl) used two fresh processes on Apple M4, one 1,024-token Llama 3.2 3B Q4-mixed session, FP16 KV and four workers. Both used the same snapshot. Each process ran a warmup and 12 measured seven-step replays. W records the executor worker that actually dequeued each job. Each worker stays on an OS thread, which may migrate across cores. Worker 0 in one process is unrelated to worker 0 in the other.

| Measured statistic | Process 1 | Process 2 |
| --- | ---: | ---: |
| Median forward | 82.14 ms | 115.71 ms |
| Steps over 100 ms | 0/84 | 84/84 |
| One worker finished last on ≥14 of 28 layers | 1/84 | 1/84 |
| Same worker last on adjacent layers | 25.57% | 26.41% |
| Same range last on adjacent layers | 31.79% | 37.52% |
| Same worker used the most CPU on adjacent layers | 26.28% | 26.68% |

No single worker consistently finished last across the slower process. The share of last finishes ranged from 22.75% to 27.21% across its four workers. Mean worker CPU per Gate/Up job rose from 836–838 µs in the first process to 1,003–1,017 µs in the second. Across the 169 other dispatches per step, worker mean CPU times were 294 µs per job in the first process and 349–351 µs in the second. Speed and process identity are confounded here.

There was a stronger association with job position. In the slower process, ranges 0 and 2 accounted for 1,979 of 2,352 last finishes (84.1%). They used 1,091 and 1,089 µs per job against 954 and 910 µs for ranges 1 and 3. Range also determines submission order. These observations do not identify the cause or isolate a hardware effect. The SVG labels report mean CPU per job and last finishes as a fraction of calls. Tooltips give each step’s numbers. Vertical separators mark replay boundaries.

## Unequal split

The [protocol](protocol.md) preceded the trace. We froze the [assignment rule](split.md) after the trace and before comparing timings. The [planner](plan.go.txt) uses elapsed time per tile, smoothed independently for the four job positions. It resets at layer zero. When the spread exceeds 8%, the next layer shifts four 32-row paired tiles from the slowest slot to the fastest. The ranges stay contiguous and cover all 256 tiles. A shared Go channel continues to deliver jobs to available workers.

B is the archived fixed binary. E runs the same timing and planning machinery as U but always assigns equal ranges. U applies the proposed changes. These three ordinary builds have identical replay fixtures, no thread locking and no cgo clocks. V separately counts actual changes. The ordinary comparison uses fresh residents for each launch direction, each execution permutation twice per direction, plus warmups and same-arm controls.

The [first preflight](preflight.jsonl) detected battery before launching any residents. The [battery restart](recovery.md) stopped on an AC reading after replay 17. Its [partial journal](battery-incomplete.jsonl) is excluded in full. For the [final attempt](stable.md) the source stayed on battery for [30 seconds of preflight](stability.jsonl) and every subsequent sample. The AC comparison remains incomplete. These descriptive timings cannot qualify for adoption and cannot be directly compared with the AC trace.

**Hold the unequal split.** Across 24 matched triplets in the [ordinary trial](trial.jsonl), positive changes mean U took longer. Each change is the median of ratios within triplets. The maximum is the longest step in each seven-forward replay.

| U relative to | Median step | Total | Maximum | Maximum wins |
| --- | ---: | ---: | ---: | ---: |
| Fixed B | +0.46% | +0.50% | +0.69% | 8/24 |
| Matched equal E | +0.33% | +0.25% | +0.30% | 9/24 |

The maximum missed the criteria against both references. B, E and U exceeded 100 ms on 1, 0 and 2 of 168 steps respectively. Their largest individual observations were 141.91, 99.94 and 108.32 ms. Same-arm total ratios ranged from 1.0003 to 1.1211. The small differences provide no clear speed benefit. This ordinary comparison had few slow steps and cannot establish how U performs in a sustained slowdown.

The separate [assignment witness](witness.jsonl) changed 716 of 1,176 assignments (60.9%) across 41 of 42 steps. It does not measure activation in the ordinary binaries. All 123 replays in the completed panels including warmups and controls matched the original output and KV signatures. Swap-outs did not increase. Race-enabled tests ran three times per temporary build, including forced uneven splits and comparison with independent Gate and Up outputs for the ordinary candidates.

## Reproduction

Replay from the repository root without weights. The [derived results](result.json) include worker CPU and wall totals normalized by job count, per-range means, power and memory guards, paired ratios and controls. In each layer array the index identifies the range. Values are worker number, thread CPU ns, elapsed ns and finish offset ns from dispatch start.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/workers/analyze.py" | cmp - "$D/workers/result.json"
python3 -B -S "$D/workers/plot.py" | cmp - "$D/workers/workers.svg"
python3 -B -S -m unittest discover -s "$D"
~~~

For a new AC run follow the [parent preparation](../README.md) through snapshot verification with a fresh private OUT, matching Go toolchain and Apple command line tools. Generated binaries and snapshots stay outside the checkout. The runner checks manifests before each launch. To reproduce the descriptive battery conditions, run trace on AC and pass --battery to trial and witness only after confirming a stable source. Source changes are confined to temporary copies.

~~~sh
python3 -B -S "$D/workers/diagnostic.py" "$OUT"
python3 -B -S "$D/workers/worker_panel.py" "$OUT" "$LLAMA_SNAPSHOT" trace
python3 -B -S "$D/workers/uneven.py" "$OUT"
python3 -B -S "$D/workers/worker_panel.py" "$OUT" "$LLAMA_SNAPSHOT" trial
python3 -B -S "$D/workers/worker_panel.py" "$OUT" "$LLAMA_SNAPSHOT" witness
python3 -B -S -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from workers.analyze import score; print(score(Path(sys.argv[2])))' "$D" "$OUT"
~~~
