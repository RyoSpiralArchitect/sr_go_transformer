# Compact four-output NEON tiles for gated FFN inference on M4

Two-session Llama 3.2 3B delivered 13.17 aggregate tokens/s on the release and 15.28 on the candidate. The median paired decode time changed by -13.96%. Automatic Darwin arm64 dispatch selects the four-output kernel for these gated FFN projections. [Frozen protocol](protocol.json) · [Adoption decision](decision.json)

## Captured Llama Down projection

Two fresh Apple M4 processes each loaded the Q4-mixed Llama 3.2 3B model, retained the 28 Down matrices, and captured two real post-SwiGLU inputs per layer over seven decode steps. Within each process, a pair of sweeps used the same weights, inputs, executable and four Go workers. The two-output kernel took 204.75 ms per 196-projection sweep at the median and the four-output tile took 157.55 ms. The median paired time change was **-21.52%**, with the candidate faster in **24/24** pairs. [Diagnostic build](build.json) · [Raw paired measurements](events.jsonl)

Median four-output/two-output time ratios were 0.7944, 0.7690 in the two processes and 0.7848, 0.7858 when the two-output and four-output implementations ran first, respectively. Median absolute change across eight same-kernel controls was 2.47%. The largest control took 2.01 times as long on its second sweep. All observations are included. All 12,544 measured projections reproduced reference output bits. The largest measured pair recorded 0 allocations and 0 allocated bytes. [Projection results](results.json)

## FFN routing

A separate untimed model replay observed the native calls at all three FFN sites over seven forwards and 28 layers. The table shows the two-session case. Single-session runs in both builds recorded zero calls to either two-row kernel. Ordered input and output bits for Gate, Up and Down matched across executables, together with final logits, KV and greedy token IDs. [Per-site witness](ffn-witness.jsonl) · [Witness builds](witness-builds.json)

| FFN site | Inputs → outputs | Release two-output calls | Candidate four-output calls |
| --- | ---: | ---: | ---: |
| Gate | 3072 → 8192 | 802,816 | 401,408 |
| Up | 3072 → 8192 | 802,816 | 401,408 |
| Down | 8192 → 3072 | 301,056 | 150,528 |

The four-output tile shares each pair of loaded FP32 activation vectors across four consecutive Q4 outputs. It retains eight-byte packed loads and the original accumulation and scale order. Dense projections and these three native FFN sites share one lazily initialized worker callback. The Go executor occupies 120 bytes in both ordinary builds. The candidate selects eligible native Q4 matrices on automatic Darwin arm64 when two nonempty sessions each contribute one activation row, four workers are available, and the gated model has width 3072 and FFN width 8192. The same geometry can occur at a prompt tail. The model timing covers steady-state decode on Apple M4. [Candidate implementation](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/4d8d6a524e091b8b41dac16a55fd2d6b68e7e090)

## Ordinary decode

Each ordinary executable used its own automatic dispatch. Each replay timed seven complete decoder forwards from a 128-token prefix per session with FP16 KV. Throughput is aggregated across the active sessions. Time ratios divide candidate time by release time within matched rounds. [Ordinary build manifests](builds.json) · [Decode results](ordinary/results.json)

| Model and block | Sessions | Release tok/s | Candidate tok/s | Median time ratio | Wave ratios | Faster rounds |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 1 | 11.05 | 10.86 | 1.0191 | 1.0117, 1.0213 | 1/8 |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 2 | 13.39 | 15.63 | 0.8547 | 0.8531, 0.8620 | 8/8 |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 1 | 48.51 | 47.79 | 0.9965 | 0.9965, 0.9825 | 4/8 |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 2 | 71.17 | 69.23 | 1.0072 | 1.0072, 1.0118 | 2/8 |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 1 | 9.83 | 10.23 | 0.9624 | 1.0041, 0.9413 | 5/8 |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 2 | 12.99 | 14.63 | 0.8653 | 0.8504, 0.8794 | 8/8 |
| [GPT-2](ordinary/gpt2.jsonl) | 1 | 119.15 | 124.62 | 0.9533 | 0.8826, 1.0142 | 5/8 |
| [GPT-2](ordinary/gpt2.jsonl) | 2 | 232.89 | 229.78 | 1.0019 | 1.0031, 0.9947 | 4/8 |

Two-session Llama won 16/16 rounds. In 16/16 both candidate samples finished before both release samples. The four wave medians were 0.8531, 0.8620, 0.8504, 0.8794. The target requires a median ratio of at most 0.995, 13 wins, eight fully separated rounds and a ratio below one in every wave. Other-model and one-session controls allow at most 1.03 overall and 1.05 in any wave. All six timing controls and every allocation and memory check passed. [Inherited rules](../m4-q4-down-20261202/protocol.json)

Every measured replay matched reference logits, live KV, generated token IDs, positions and workspace sizes. The median allocation counts per seven-step replay were 14 and 14 on release and candidate respectively. The corresponding byte counts were 29,568 and 29,568. The host reported at least 43% sampled free memory and 0 new swapouts across ordinary blocks. [Acquisition order and hashes](ordinary/collection.jsonl)

## Reproduce

From a full checkout, replay the archived results on Linux or macOS with Python's standard library.

```sh
v=validation/performance/m4-compact-down-four-20261202
python3 -B -S "$v/ffn_witness.py" score "$v/ffn-witness.jsonl"
python3 -B -S "$v/compact.py" score-screen "$v/events.jsonl"
python3 -B -S "$v/compact.py" decision "$v/ordinary" --screen "$v/events.jsonl" --witness "$v/ffn-witness.jsonl"
python3 -B -S -m unittest discover -s "$v"
```

For fresh measurements use native Go 1.27.1 on an Apple M4 and a Git checkout containing the pinned revisions. Set `LLAMA_SNAPSHOT`, `QWEN_SNAPSHOT` and `GPT2_SNAPSHOT` to local model snapshots matching the file manifests in the raw journals. The runner stages the weights through symlinks. Use new output directories for each acquisition.

```sh
set -eu
v=validation/performance/m4-compact-down-four-20261202
out=$(mktemp -d)
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/fixture"
python3 -B -S "$v/compact.py" build "$out/fixture/B" "$out/arms"
python3 -B -S "$v/ffn_witness.py" build "$out/fixture/B" "$out/witness-build"
python3 -B -S "$v/ffn_witness.py" run "$LLAMA_SNAPSHOT" "$out/witness-build" "$out/witness"
python3 -B -S "$v/ffn_witness.py" score "$out/witness/ffn-witness.jsonl"
python3 -B -S "$v/compact.py" screen "$LLAMA_SNAPSHOT" "$out/arms" "$out/screen"
python3 -B -S "$v/compact.py" score-screen "$out/screen/events.jsonl"
```

After the projection screen passes, run the ordinary comparison and score both journals.

```sh
python3 -B -S "$v/compact.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/arms" "$out/ordinary" --screen "$out/screen/events.jsonl"
python3 -B -S "$v/compact.py" score-ordinary "$out/ordinary" --screen "$out/screen/events.jsonl"
python3 -B -S "$v/compact.py" decision "$out/ordinary" --screen "$out/screen/events.jsonl" --witness "$out/witness/ffn-witness.jsonl"
```
