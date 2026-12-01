# Automatic Q4 projections on Apple M4

The ordinary Darwin arm64 binary selects the existing packed Q4 one-row and two-row NEON kernels for eligible attention and feed-forward weights. Both measured executables include the preceding Q8 vocabulary-head optimization. This comparison measures the effect of starting the previous and current binaries with the Q4 setting **unset**. The incremental benefit for users who already selected `all+attention` was outside the timing study. GPT-2 gains automatic selection for both matrices in its GELU MLP.

## Measured decode

Apple M4, four Go workers, Go 1.27.1, Q4-mixed weights, FP16 KV and 128 tokens of prompt per session. Each replay measures seven resident greedy decode forwards. At two sessions each forward emits two tokens. Tokens per second are aggregate medians. Paired time ratios are calculated within each round. Lower ratios are faster.

| Model | Sessions | Before (tok/s) | After (tok/s) | Paired time ratio | Faster rounds | Fully separated rounds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Llama 3.2 3B | 1 | 4.50 | 7.71 | 0.592 | 8/8 | 8/8 |
| Llama 3.2 3B | 2 | 7.45 | 11.42 | 0.641 | 8/8 | 8/8 |
| Qwen2.5 0.5B Instruct | 1 | 24.11 | 35.84 | 0.731 | 8/8 | 7/8 |
| Qwen2.5 0.5B Instruct | 2 | 41.52 | 57.07 | 0.740 | 8/8 | 8/8 |
| GPT-2 | 1 | 88.23 | 117.62 | 0.760 | 8/8 | 7/8 |
| GPT-2 | 2 | 128.01 | 161.59 | 0.797 | 8/8 | 8/8 |

Both row counts passed the decision rule on all three models. The largest same-process repeat deviation was 10.5% (Qwen2.5 0.5B Instruct, one session, candidate). Both binaries recorded the same medians in every case, 14 allocations and 29,568 allocated bytes over seven steps. The minimum sampled host free memory was 49%, with zero new swapouts. End-of-wave RSS for both processes is in the results.

All timed replays compare every logit, live KV entry, greedy ID, cache position, KV capacity and workspace size against the preceding release's archived signatures. The timer covers the model forward. Loading and quantization, prompt prefill, greedy selection, signature hashing, HTTP handling and serialization are outside that interval. The timed models all have tied vocabulary heads.

After timed collection each Llama process also profiled four fresh replays at each session count. These flat Go CPU samples include checkpoint restoration and hashing. The rows below show CPU milliseconds attributed to the targeted dot divided by all sampled CPU milliseconds in that profile.

| Sessions | Baseline Go dot | Candidate NEON dot |
| ---: | ---: | ---: |
| 1 | 6,500/16,130 (40.3%) | 3,520/9,500 (37.1%) |
| 2 | 17,970/26,070 (68.9%) | 11,810/17,400 (67.9%) |

The candidate's one-session profile also attributes 2,420 CPU ms to `runtime.pthread_cond_signal` and 1,640 to `runtime.pthread_cond_wait`, together 42.7% of samples. A comparison of worker wake-up frequency and per-projection task sizes would distinguish scheduling cost from time inside the dot. At two sessions the NEON pair dot accounts for 67.9% of samples. [CPU profiles and complete flat counts](profiles/summary.json)

The separate ordinary CLI check requests four successive greedy positions and hashes every float32 logit. It covers all three models at Q4-mixed, a full Q4 GPT-2 vocabulary head, and the `0` and `all+attention` controls for Llama and GPT-2 Q4-mixed. The Llama CLI output also matches the preceding release's archived full-vector hashes. [CLI outputs](cli.json)

## Decision rule

The [protocol](protocol.json), [per-file and executable digests](builds.json), and resident runner were committed before timing. Two new processes per wave load the same pinned snapshot. The second wave reverses process load and session order. In each round two samples from A and two from B appear in balanced positions. Each sample sums two replays. The per-model/per-session result contains eight rounds, 64 replays and both same-process repeat ratios.

To enable a row count automatically, every model must have a median paired time ratio at most 0.95, at least seven faster rounds, at least six rounds with both B samples faster than both A samples, and a median below one in each wave. The median improvement must exceed the larger median absolute deviation of the two within-arm repeat ratios from one. Sampled host free memory must stay at or above 30% with zero new swapouts. Exits record process RSS after measurement. [All results](results.json) · [Llama journal](llama32-3b.jsonl) · [Qwen journal](qwen25.jsonl) · [GPT-2 journal](gpt2.jsonl)

## Kernel experiments

Three projection shapes were screened with one and two input rows at one and four workers. Each independent process runs 12 projections per case. Each comparison covers six paired rounds, switching process order. At four workers, native/reference median times for single-row Gate/Up and Down were 0.498 and 0.521. The corresponding two-row ratios were 0.576 and 0.578. At one worker these four ratios were 0.497, 0.547, 0.758 and 0.756. Native won all six rounds for each FFN case. The smaller 896×128 K/V projection was noisier, with five of six wins for each two-row case. [Native and Go samples](native-vs-go.jsonl)

Two candidate assembly rewrites were tested against the existing opt-in NEON implementation. A 16-entry lookup of FP16 high bytes followed by exact widening gave median ratios from 0.990 to 1.120 across the 12 cases. Loading packed weights in 16-byte chunks gave 0.959–1.048. This latter variant shortened two-row Down at four workers in six of six rounds (0.976), while single-row Gate/Up got slower at both worker counts. Neither rewrite qualified for broad use. The shipped assembly is byte-identical to the preceding release. [Half-lookup samples](half-lookup.jsonl) · [Wider-load samples](wide-load.jsonl) · [Screen build identities](micro-builds.json)

## Reproduce

Run from a full Git checkout containing both pinned revisions, with Go 1.27.1 for darwin/arm64 on PATH. Supply local snapshot directories with the files and hashes listed in the journals. Staging uses symlinks. The build and measurement output directories must be fresh. The archive replay and regression checks also run offline on Linux with Python 3.10 or later.

```sh
v=validation/performance/m4-q4-dot-20261202
out=$(mktemp -d)
python3 -B -S "$v/study.py" build "$out/builds"
python3 -B -S "$v/study.py" run llama32-3b "$LLAMA_SNAPSHOT" "$out/builds" "$out/llama32-3b"
python3 -B -S "$v/study.py" run qwen25 "$QWEN_SNAPSHOT" "$out/builds" "$out/qwen25"
python3 -B -S "$v/study.py" run gpt2 "$GPT2_SNAPSHOT" "$out/builds" "$out/gpt2"
for model in llama32-3b qwen25 gpt2; do
  cp "$out/$model/events.jsonl" "$out/$model.jsonl"
done
python3 -B -S "$v/assess.py" --directory "$out"
python3 -B -S "$v/profiles.py" "$out/llama32-3b" "$out/builds" "$out/profiles"
python3 -B -S "$v/cli_check.py" "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/cli"
for mode in native-vs-go half-lookup wide-load; do
  python3 -B -S "$v/micro.py" "$mode" "$out/screen-$mode"
done
python3 -B -S -m unittest discover -s "$v"
```
