# Two-session Q4 Down projection on Apple M4

Keep the released kernel. The proposed optimization missed the frozen adoption criteria. Across 16 paired Llama two-session rounds the median time change was +1.94%. The candidate was faster in 7/16 rounds, with both candidate measurements beating both reference measurements in 3/16. The four wave time ratios were 1.0059, 1.0040, 1.0373, 0.9610.

## Resident inference

Four fixed Go workers, a 128-token prompt per session, Q4-mixed weights and FP16 KV. The two executables use the released dispatcher (A) and the eligible 16-byte Down projection (B). The released resident binary has the same SHA-256 as the preceding M4 scheduling study. The three models have tied vocabulary heads. Each replay times seven model forwards. Prefix preparation, output hashing, greedy token selection and HTTP handling run outside the timer. Two sessions yield two output tokens per forward. Ratios divide candidate time by reference time within each balanced round.

| Model | Sessions | Release tok/s | Candidate tok/s | Paired time B/A | Faster rounds | Fully separated rounds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Llama 3.2 3B, first crossover | 1 | 7.92 | 8.22 | 0.9716 | 5/8 | 2/8 |
| Llama 3.2 3B, first crossover | 2 | 10.89 | 10.69 | 1.0059 | 4/8 | 1/8 |
| Qwen2.5 0.5B Instruct | 1 | 32.70 | 32.90 | 1.0278 | 3/8 | 1/8 |
| Qwen2.5 0.5B Instruct | 2 | 60.36 | 57.19 | 1.0321 | 1/8 | 1/8 |
| Llama 3.2 3B, second crossover | 1 | 10.19 | 9.73 | 1.0505 | 1/8 | 1/8 |
| Llama 3.2 3B, second crossover | 2 | 10.50 | 10.42 | 1.0365 | 3/8 | 2/8 |
| GPT-2 | 1 | 151.44 | 149.28 | 1.0085 | 3/8 | 1/8 |
| GPT-2 | 2 | 238.14 | 226.89 | 1.0274 | 3/8 | 0/8 |
| Llama 3.2 3B, combined primary outcome | 2 | 10.87 | 10.58 | 1.0194 | 7/16 | 3/16 |

Three controls exceeded a regression limit.

| Control | Sessions | Paired median | Wave ratios |
| --- | ---: | ---: | --- |
| Qwen2.5 0.5B Instruct | 2 | 1.0321 | 1.0174, 1.0966 |
| Llama 3.2 3B, second crossover | 1 | 1.0505 | 1.0259, 1.0653 |
| GPT-2 | 2 | 1.0274 | 1.0851, 0.9806 |

Across the primary Llama rounds, the median absolute within-binary repeat deviations were 6.17% for the reference and 6.47% for the candidate.

The primary measure pools two independent Llama 3.2 3B crossovers. Each crossover restarts both executables, reverses session and load order in its second wave, and contains two samples per arm per round with two replays per sample. The prespecified criterion admits a small end-to-end improvement at a median ratio of 0.995 or below, with at least 13/16 faster rounds, eight fully separated rounds and all four wave medians below 1. Controls have 3% median and 5% per-wave regression limits. The replay checks the entire ordered schedule, rejects reused Llama timings and validates the source-journal hashes and disjoint acquisition times. [Frozen protocol](protocol.json) · [Ordinary builds](builds.json) · [Collection times and journal hashes](collection.json) · [Results](results.json)

All 512 timed replays reproduced every FP32 logit, live FP16 KV value, greedy token ID, cache position and workspace/KV footprint in the previous release signatures. The lowest recorded free memory was 60%. No new swapouts occurred. Each arm's median was 14 allocations and 29,568 allocated bytes per seven-step replay in every case.

## What the candidate executes

The old kernel loads eight packed bytes for each group of sixteen four-bit weights. The candidate loads sixteen bytes from each of two output rows, interleaves the low and high nibbles, and uses each decoded group for both activations. It preserves the accumulation lanes, FMA order, reduction and scale application of each 64-weight block.

Only the semantic feed-forward Down call can select the new entry point. The measured matrix has 8,192 columns and 3,072 rows. The candidate selects it with an eligible native Q4 weight, automatic Darwin arm64 mode, four fixed workers and two nonempty sessions with one activation row each. That geometry also occurs at the tail of a prompt or in a mixed prompt/decode batch. The wall-clock study measures steady-state decode on Apple M4. The exceptional-input check routes nonfinite or overflow-risk inputs through the released fallback. The candidate's shared projection descriptor adds eight bytes per executor. [Candidate source](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/2677cb242026067501c771a2106260450a3250e7)

Two separately instrumented model executables hashed the input and output at every Down boundary before bias or residual addition. All 196 boundaries per seven-forward Llama replay matched at each session count, including the full ordered FP32 activation buffers. The observed wide pair count was 301,056 at two sessions in the candidate and zero at one session and in both reference cases. Ordinary timing uses separately built executables. [Boundary evidence](witness.jsonl)

## Projection benchmark

The projection benchmark sends the same synthetic activations and packed weights through the ordinary dispatch helper in each executable. Its shapes are 3072→8192 for Gate/Up and 8192→3072 for Down. The single-prompt control submits two activation rows from one session. Each of eight fresh-process pairs measures 24 projections per case and crosses process order. Full input and output hashes are checked separately. The microbenchmark criterion requires at least six faster rounds for two-row Down at four workers and a median ratio below 1. The allocation check requires every timed sample to report zero B/op and zero allocs/op.

| Projection | Rows | Workers | Median time B/A | Faster rounds |
| --- | ---: | ---: | ---: | ---: |
| GateUp | 1 | 1 | 1.1553 | 3/8 |
| GateUp | 1 | 4 | 1.0120 | 2/8 |
| GateUp | 2 | 1 | 0.9777 | 5/8 |
| GateUp | 2 | 4 | 1.0110 | 3/8 |
| Down | 1 | 1 | 1.0064 | 4/8 |
| Down | 1 | 4 | 1.0562 | 3/8 |
| Down | 2 | 1 | 1.0742 | 0/8 |
| Down | 2 | 4 | 1.0615 | 2/8 |
| DownOnePrompt | 2 | 4 | 1.0141 | 4/8 |

The per-projection criterion failed. All nine input/output vector pairs matched.
One Gate/Up single-row, four-worker candidate sample reported 221 B/op and 0 allocs/op. All remaining per-projection samples reported zero for both counters.

As a separate diagnostic, switching only the packed-load kernel in the same candidate executable gave a 16-byte/8-byte median ratio of 0.9275 for two-row Down with four workers (6/8 faster rounds). The dispatch code, descriptor and weight layout in that comparison are identical. The per-round width ratios ranged from 0.560 to 1.371. That variation limits precision. The frozen adoption rule uses the ordinary release/candidate comparison.

[Raw projection measurements and vector hashes](micro.jsonl) · [Same-executable load-width samples](widths.jsonl) · [Load-width design](load-control.json) · [Diagnostic build identities](aux-builds.json) · [Llama first](llama-first.jsonl) · [Qwen2.5 0.5B Instruct](qwen.jsonl) · [Llama second](llama-second.jsonl) · [GPT-2](gpt2.jsonl)

## Reproduction

Use a Git checkout containing both pinned revisions, a native Apple M4, Go 1.27.1, Python 3.10+ and the three local model snapshots with the hashes recorded in the journals. Each output directory must be new. The previous study builds the reference fixture with the original release sources. Put Go 1.27.1 on PATH before running these commands.

```sh
out=$(mktemp -d)
v=validation/performance/m4-q4-down-20261202
prev=validation/performance/m4-q4-dot-20261202
python3 -B -S "$prev/study.py" build "$out/previous"
python3 -B -S "$v/down.py" build "$out/previous/B" "$out/builds"
python3 -B -S "$v/kernels.py" build "$out/previous/B" "$out/aux"
python3 -B -S "$v/down.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/builds" "$out/study"
python3 -B -S "$v/kernels.py" micro "$out/aux" "$out/micro"
python3 -B -S "$v/kernels.py" witness "$LLAMA_SNAPSHOT" "$out/aux" "$out/witness"
cp "$out/micro/micro.jsonl" "$out/micro/widths.jsonl" "$out/witness/witness.jsonl" "$out/study/"
python3 -B -S "$v/kernels.py" score --directory "$out/study"
```

Replay the published evidence on Linux or macOS with Python alone.

```sh
v=validation/performance/m4-q4-down-20261202
python3 -B -S "$v/kernels.py" score
python3 -B -S -m unittest discover -s "$v"
```
