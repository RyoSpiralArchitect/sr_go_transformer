# Two-session Q4 attention projections on Apple M4

The median aggregate rate for Llama 3.2 3B was **14.12 → 16.06 tokens/s** (+13.73%). The median time change within matched rounds was -6.57%, with 13/16 faster rounds and 9/16 fully separated rounds. The release now dispatches these four attention projections to the four-output kernel.

## Candidate

The released FFN already computes four consecutive output channels for each pair of input rows. The candidate applies this kernel to Q, K, V and O when the model width is 3072, the gated FFN width is 8192, the KV width is 1024, and two active sessions each contribute one row to a four-worker executor. It checks the shared Q/K/V input once and checks the attention output separately before O. Each matrix must have native Q4 storage of the expected dimensions. The matching batch can also occur at a prompt tail. The tests below time steady-state decode with Q4-mixed weights and FP16 KV. Both executors occupy 120 bytes. [Candidate source](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/02989fdfedebf5f22ca6f04f83d79bbcbad2c95b) · [Frozen protocol](protocol.json)

## Release profile

The #99 release was rebuilt and matched the executable used when the FFN optimization was adopted. We profiled four seven-forward Llama replays with two sessions and four workers. Of 10.60 sampled CPU seconds, 0.36 were in the two-output Q4 dot, 1.23 in the four-output FFN dot, 1.12 in the Q8 head dot, and 7.59 in Go's Darwin condition-variable signal and wait calls. These are samples across threads. Adoption depends on the separately measured decoder wall time. [Raw pprof](release-2.pb.gz) · [Flat samples](profile.json)

## Attention routing and output

A separate instrumented process counted the native dot calls inside each projection over seven steps and 28 layers. For one session, both arms used the single-row four-output dot. For two sessions, the following counts were observed. Every site's ordered FP32 input and output matched across arms, as did final logits, live KV, token IDs and positions. [Untimed witness](attention-witness.jsonl) · [Witness binaries](witness-builds.json)

| Site | Dimensions, in → out | One-session calls per arm | Two-session release calls | Two-session candidate calls |
| --- | --- | ---: | ---: | ---: |
| Q | 3072 → 3072 | 150,528 | 301,056 | 150,528 |
| K | 3072 → 1024 | 50,176 | 100,352 | 50,176 |
| V | 3072 → 1024 | 50,176 | 100,352 | 50,176 |
| O | 3072 → 3072 | 150,528 | 301,056 | 150,528 |

## Ordinary decoder

The optional stage-timing probe includes the shared Q/K/V input check and the separate O check in layer projection time. After review, the offline replay also pins the pre-collection revision's witness helper and reproduces the original decision. [Original collector](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/53114fd6c4ae54e778713ea20e6d64a227abc660)

The ordinary binaries used automatic dispatch and had no site counters or timing hooks in their runtime sources. Each paired round used repeated observations of both arms within each wave. Two sessions emit two tokens per forward. The timed interval covers the seven forward calls after a 128-token prefix. Prefix preparation, signatures and HTTP work are outside the timer. [Builds](builds.json) · [Collection order](ordinary/collection.jsonl) · [Full results and adoption decision](ordinary/results.json)

| Model and block | Sessions | Release tok/s | Candidate tok/s | Paired time B/A | Wave medians | Faster rounds |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 1 | 10.77 | 11.36 | 0.9937 | 0.9674, 1.0008 | 5/8 |
| [Llama 3.2 3B, first](ordinary/llama-first.jsonl) | 2 | 15.09 | 17.36 | 0.9243 | 0.8971, 0.9287 | 7/8 |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 1 | 51.34 | 52.86 | 0.9786 | 1.0381, 0.9498 | 5/8 |
| [Qwen2.5 0.5B](ordinary/qwen.jsonl) | 2 | 77.66 | 75.17 | 1.0002 | 1.0403, 0.9672 | 4/8 |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 1 | 8.89 | 9.07 | 0.9419 | 0.9369, 0.9805 | 5/8 |
| [Llama 3.2 3B, second](ordinary/llama-second.jsonl) | 2 | 11.94 | 12.93 | 0.9390 | 0.9154, 0.9476 | 6/8 |
| [GPT-2](ordinary/gpt2.jsonl) | 1 | 145.94 | 143.08 | 1.0133 | 1.0280, 1.0124 | 2/8 |
| [GPT-2](ordinary/gpt2.jsonl) | 2 | 225.66 | 235.55 | 0.9747 | 1.0067, 0.9486 | 6/8 |

The two-session Llama target requires a median time ratio of at most 0.995, at least 13/16 wins, at least 8/16 fully separated rounds, and every wave below 1. The four wave ratios were 0.8971, 0.9287, 0.9154, 0.9476. Each control allows a median ratio of at most 1.03 and wave medians of at most 1.05.
All timing controls passed. A process snapshot recorded unrelated compilation during the second Llama block on this shared M4. [Host observation](shared-host.json) Every round is included. Within-binary median absolute repeat differences on the target were 7.82% (release) and 4.03% (candidate).

All 512 timed replays matched their reference signatures. The minimum sampled free memory was 35%, with 0 new swapouts across the blocks.
Median allocation counts per replay were 14/14 and allocated bytes were 29,568/29,568 (release/candidate).

## Reproduce

Replay the complete archived comparison offline using Python 3.

```sh
v=validation/performance/m4-compact-attention-20261202
python3 -B -S "$v/attention_witness.py" score "$v/attention-witness.jsonl"
python3 -B -S "$v/attention.py" score "$v/ordinary" --witness "$v/attention-witness.jsonl"
python3 -B -S -m unittest discover -s "$v"
```

For fresh collection, use an Apple M4, Go 1.27.1 for Darwin arm64, a full Git history containing the two commits in the protocol, and the local Llama, Qwen and GPT-2 snapshots recorded in the block journals. Each build and run writes to its own fresh directory. Ordinary measurements begin after the untimed witness passes.

```sh
set -eu
v=validation/performance/m4-compact-attention-20261202
out=$(mktemp -d)
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/fixture"
python3 -B -S "$v/profile_attention.py" "$out/fixture/B" "$LLAMA_SNAPSHOT" "$out/profile"
python3 -B -S "$v/attention.py" build "$out/fixture/B" "$out/arms"
python3 -B -S "$v/attention_witness.py" build "$out/fixture/B" "$out/witness-build"
python3 -B -S "$v/attention_witness.py" run "$LLAMA_SNAPSHOT" "$out/witness-build" "$out/witness"
witness="$out/witness/attention-witness.jsonl"
python3 -B -S "$v/attention.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/arms" "$out/ordinary" --witness "$witness"
python3 -B -S "$v/attention.py" score "$out/ordinary" --witness "$witness"
```
