# Qwen2.5-0.5B long-context attention on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

Qwen2.5-0.5B-Instruct has 14 query heads, two KV heads and a head dimension of 64. In arm A each query head reads FP16 keys and values separately. Arm B partitions the seven query heads sharing each KV head into groups of three and four. Each group shares FP16-to-FP32 conversions and keeps each query's accumulation order. Two KV heads yield four independent tasks per session. The candidate dispatch requires Darwin arm64, four lanes, one or two single-token rows from distinct sessions, a long enough prefix and sufficient score scratch in the existing workspace. [Protocol](protocol.json) · [Arm A](A.json) · [Arm B](B.json)

## Results

The predeclared comparison selected **B**, the split three- and four-head implementation. The six rows below report uninstrumented forward time for a decode step. Each arm column is its median seven-forward duration divided by seven. The ratio is the median of the four within-pair B/A ratios. Each two-session forward advances both sessions by one token. [Ordinary journal](ordinary.jsonl) · [Full results](results.json)

| Sessions | Prefix | A (ms/forward) | B (ms/forward) | B/A paired median | B wins | Same-arm variation | Timing criteria |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 128 | 17.74 | 17.71 | 0.9985 | 2/4 | 6.27% | Pass |
| 1 | 1,024 | 24.52 | 18.93 | 0.7715 | 4/4 | 4.23% | Pass |
| 1 | 4,096 | 57.44 | 33.06 | 0.5693 | 4/4 | 1.75% | Pass |
| 2 | 128 | 25.78 | 24.96 | 0.9748 | 3/4 | 50.37% | Pass |
| 2 | 1,024 | 128.51 | 61.84 | 0.4977 | 4/4 | 52.81% | Pass |
| 2 | 4,096 | 106.23 | 64.56 | 0.5985 | 4/4 | 9.39% | Pass |

The two-session 128- and 1,024-token same-arm controls varied by 50.37% and 52.81%. The paired medians met the regression limits at these two lengths. The 4,096-token result in each session condition also cleared its same-arm noise criterion.

The diagnostic builds measured the full attention interval, including the worker join, in a separate seven-step replay at each checkpoint. A second replay verified actual leaf calls. [Release stage journal](stage-A.jsonl) · [Candidate stage journal](stage-B.jsonl)

| Sessions | Prefix | A attention (ms/forward) | B attention (ms/forward) | A attention / forward | B attention / forward |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 128 | 4.17 | 3.66 | 16.8% | 19.4% |
| 1 | 1,024 | 9.63 | 5.99 | 39.6% | 23.9% |
| 1 | 4,096 | 43.76 | 20.76 | 71.6% | 53.7% |
| 2 | 128 | 3.01 | 3.36 | 10.3% | 11.1% |
| 2 | 1,024 | 19.08 | 9.39 | 44.0% | 27.3% |
| 2 | 4,096 | 84.71 | 34.54 | 76.1% | 58.7% |

Across the 84 ordinary and 12 stage-timed replays, all eight logit digests and greedy token vectors, final positions and stored KV signatures matched within each condition. The 128-token control used per-head attention in both builds. At 1,024 and 4,096 tokens the candidate executed both subgroups in every layer. Minimum sampled free memory was 77% and the system swapout counter increased by 0.

## Measurement

The real-model measurements use a persistent four-worker executor on Apple M4. The same dispatch can select public calls without a persistent executor when Go provides four lanes. These calls create goroutines for each parallel kernel. Their end-to-end speed is outside this measurement.

The pinned checkpoint runs with Q4-mixed weights, FP16 KV, four Go workers and a context of 4,103 positions. Each session uses a different evaluation document. The harness tokenizes the prompt once, repeats the encoded document body and advances the prefix in chunks of 32 tokens per session to 128, 1,024 and 4,096 tokens. Each checkpoint records the incremental and cumulative prefill time. Staging verifies the model and tokenizer files against their SHA-256 hashes. [Corpus](../../quality/corpus.json) · [Checkpoint identity and file hashes](../m4-sampling-cutoff-20261203/http-protocol.json)

Each replay forks the same page-aligned prefix. Its seven forward calls each append one token per session. Timers bracket the normal model calls and include worker joins and KV append. The harness computes greedy token IDs, hashes and allocation deltas outside each call's elapsed interval. Model loading and tokenization finish before the resident process reports ready. Across arms and replays, the scorer compares all eight full-logit hashes and token-ID vectors, including the prefill output. It also compares the ending positions, allocated KV payload and digest of every live FP16 key and value. [Resident harness](resident_test.go.txt) · [Replay checks](replay.py)

Dedicated instrumented processes collect one attention-stage observation per arm and case. The stage time is the sum of 168 joined attention calls across 24 layers and seven decode steps. A separate replay from the same prefix counts actual calls to the per-head FP16 leaf and the three- and four-head leaves and verifies identical output. Stage duration divided by forward duration from the same instrumented replay gives its attention share. Each arm has one stage observation per case. [Stage instrumentation](instrument.py) · [Stage timing and route witness](stage_test.go.txt)

Two resident ordinary executables supply the release comparison. After one warm replay per arm and case, the six pair orders are `AB BA AA BA AB BB`. Each member's time is the sum of its seven forward calls. For the four mixed pairs the scorer computes B/A, with smaller ratios favoring B. The two same-executable pairs supply the median absolute relative change used to estimate local variation. The release decision covers ordinary decode on this model and hardware. The short prefix serves as a control and the prefill records are diagnostic. [Collection driver](bench.py)

## Decision criteria

For each session count, the paired median B/A must be at most 1.03 at 128 tokens, 1.02 at 1,024 and 0.98 at 4,096. At 4,096, B must also win at least three of four mixed pairs and its median reduction must exceed the same-executable variation. The decision requires exact signatures and the expected leaf counts, a sampled free-memory minimum of 30% and zero new system swapouts across the collection. These thresholds were fixed before timing. [Scored cells](results.json) · [Release decision](decision.json)

## Reproduce

Run the archive checks from the repository root with Python 3.10 or newer. To check a release, set `PUBLICATION_REV` to the PR integration or pushed revision that first introduced this decision on the target branch.

~~~sh
study=validation/performance/m4-qwen-kv7-20261204
python3 -B -S "$study/bench.py" score "$study"
python3 -B -S -m unittest discover -s "$study"
python3 -B -S "$study/release.py" "$PUBLICATION_REV"
~~~

For a new collection, use an Apple M4 and Go 1.27.1 for darwin/arm64 with the repository's Go module dependencies already cached. A full Git clone containing both source commits is required to build the two arms. Set `QWEN_SNAPSHOT` to the local snapshot at revision `7ae557604adf67be50417f59c2c2f167def9a775`. Keep that directory available throughout all three phases. The three phases write distinct journals in the same fresh output directory and verifies the model files and executable identities before measuring.

~~~sh
set -eu
study=validation/performance/m4-qwen-kv7-20261204
out=$(mktemp -d)
export GOMAXPROCS=4 GOENV=off GOTOOLCHAIN=local GOWORK=off
export GOPROXY=off GOSUMDB=off HF_HUB_OFFLINE=1
python3 -B -S "$study/bench.py" build b6a8ca38446aa55acb7c9acdb4ee7677c622f669 "$out/builds" --arm A
python3 -B -S "$study/bench.py" build fc2bab3b4c8128f48b908f87b7bc43464afd6820 "$out/builds" --arm B
cmp "$study/A.json" "$out/builds/A.json"
cmp "$study/B.json" "$out/builds/B.json"
python3 -B -S "$study/bench.py" run "$QWEN_SNAPSHOT" "$out/builds" "$out/live" --phase stage-A
python3 -B -S "$study/bench.py" run "$QWEN_SNAPSHOT" "$out/builds" "$out/live" --phase stage-B
python3 -B -S "$study/bench.py" run "$QWEN_SNAPSHOT" "$out/builds" "$out/live" --phase ordinary
python3 -B -S "$study/bench.py" score "$out/live" --builds "$out/builds"
~~~
