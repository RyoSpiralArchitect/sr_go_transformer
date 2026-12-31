# Qwen decode timing across fresh M4 residents

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

The earlier Apple M4 study held the grouped prefill candidate after a 5.87% increase in seven decode calls immediately after the final prefill tile at 4,096 tokens and two sessions. This experiment uses the exact earlier resident binaries, the Qwen2.5-0.5B-Instruct snapshot with Q4-mixed weights, four workers and FP16 KV. It regenerates the page-aligned input with build A and checks the full snapshot digest against the earlier archive. [Previous study](../m4-qwen-decode-control-20261204/README.md)

## Design

Each of eight blocks launches three new residents. A0 and A1 run the same executable. C runs the grouped prefill candidate. Four launch-order and measurement-order combinations each occur twice. The order of the within-C tile switch is independently balanced. A1 always launches in the middle. Loading, warmup and verification use a fixed sequence. Requests to the three residents are serial. The two sessions within each request share the four-worker pool. [Frozen protocol](protocol.json)

| Comparison | Numerator | Denominator |
| --- | --- | --- |
| Common prefill | C after the legacy tile | A0 after the legacy tile |
| Separate processes, same binary | A1 after the legacy tile | A0 after the legacy tile |
| Tile switch in one process | C after the grouped tile | C after the legacy tile |

Every sample decodes the same seven inputs from a fork of the same immutable KV snapshot. The preceding 32-token tile runs on a separate KV fork and shares the decode workspace. Each resident first warms its legacy tile. C also warms the grouped path before this legacy warmup. Seven-forward timing sums the individual calls. It excludes the tile and the intervening logits copy. The scorer validates output parity for each warm and timed sample. [Fixture](../m4-qwen-decode-control-20261204/samekv/fixture.go.txt)

## Results

All 48 timed and 32 warmup samples reproduced the earlier complete logit signatures, greedy token IDs, cursor positions and final KV. The eight timed blocks used 24 fresh measurement processes. Minimum sampled free memory was 78%, and the swapout count remained at zero. [Raw timing journal](trials.jsonl) · [Exact paired ratios](result.json)

| Comparison | Seven decode calls | Calls 2–4 | Final prefill tile | Seven-call pairs above 1.05 |
| --- | ---: | ---: | ---: | ---: |
| Common prefill | 1.0161 | 1.0094 | 1.0170 | 1/8 |
| Separate processes, same binary | 1.0237 | 1.0086 | 1.0272 | 2/8 |
| Tile switch in one process | 0.9896 | 0.9953 | 0.6625 | 2/8 |

Entries are medians of paired duration ratios. Lower ratios are faster. The within-process grouped tile reduced duration in all eight pairs. With both executables using the legacy tile, the median ratios for calls 2, 3 and 4 individually were 1.0013, 1.0145 and 1.0156. The corresponding within-process ratios were 0.9846, 1.0168 and 1.0100. The earlier concentration in calls 2–4 did not recur in the medians. The sum of calls 2–4 still exceeded 1.05 in three common-prefill pairs and two within-process pairs.

| Comparison | Numerator launched earlier | Numerator launched later | Numerator measured first | Numerator measured second |
| --- | ---: | ---: | ---: | ---: |
| Common prefill | 1.0290 | 1.0085 | 1.0304 | 1.0071 |
| Separate processes, same binary | 1.0286 | 1.0071 | 1.0390 | 1.0043 |
| Tile switch in one process | | | 0.9843 | 1.0455 |

This table shows seven-call medians for four pairs per column. Order is relative to the other resident or tile in the pair. The common-prefill and same-binary comparisons show similar marginal ordering differences. The joint order cells have two pairs each and show considerable variation. Seven-call ratios ranged from 0.7369 to 1.1270 with common prefill, 0.8270 to 1.1228 across identical binaries, and 0.7513 to 1.0910 within C. A0 participates in both between-process contrasts and the within-C switch always runs last. Recent work by each resident can contribute to the observed differences. The same-binary comparison also gives a first-forward ratio of 1.0502, alongside 1.0746 in the common-prefill comparison. These observations leave both the earlier decode increase and the mechanism of the order differences unresolved.

The new tests cover the common-prefill contrast and the within-process tile contrast under the frozen schedule. The earlier between-executable comparison of A's legacy tile and C's grouped tile remains the release evidence for that condition. The grouped tile remains a candidate.

## Replay

Run the archive checks from the repository root with Python 3.10 or newer.

~~~sh
D=validation/performance/m4-qwen-decode-factorial-20261204
python3 -B -S "$D/replay.py" "$D"
python3 -B -S -m unittest discover -s "$D"
~~~

For a fresh M4 run, use the original Go 1.27.1 darwin/arm64 toolchain on PATH, the pinned model snapshot and new output directories. The collector checks both executable and build manifest hashes, and copies the manifests alongside the new journal.

~~~sh
python3 -B -S "$D/collect.py" build A "$BUILDS"
python3 -B -S "$D/collect.py" build C "$BUILDS"
python3 -B -S "$D/collect.py" run "$QWEN_SNAPSHOT" "$BUILDS" "$RUN"
python3 -B -S "$D/replay.py" "$RUN"
~~~

The earlier full-checkout source verifier can also reconstruct both packages from their pinned revisions. The raw journal includes memory and swapout samples. Live snapshots and model weights stay outside Git. [Build verifier](../m4-qwen-decode-control-20261204/samekv/verify_sources.py)
