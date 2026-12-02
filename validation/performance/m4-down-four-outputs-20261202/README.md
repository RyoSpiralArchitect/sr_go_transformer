# Four output channels per NEON Down call on Apple M4

The candidate reduced median paired whole-decode time by 6.19% in the two-session Llama 3.2 3B target. Aggregate throughput rose from 13.79 to 15.06 tokens/s. The candidate won 12 of 16 rounds against a minimum of 13, and one of the four waves favored the release. The Llama single-session and GPT-2 two-session controls also missed their limits. The released dispatcher retains its two-output kernel and 120-byte executor. The candidate’s extra cached callback took the executor to 128 bytes. [Ordinary measurements](ordinary/results.json) · [Initial footprint check](https://github.com/RyoSpiralArchitect/sr_go_transformer/actions/runs/46791568556/job/143155059062)

## Real Llama projection

Each process loaded the Q4-mixed Llama 3.2 3B snapshot, captured both post-SwiGLU activation rows at all 28 layers over seven decode steps, and retained the model's actual packed Down weights and block scales. The 128-token prefixes and FP16 KV checkpoint match the previous trial. Each timed sweep replayed all 196 projections with four Go workers. For every pair the dispatcher, executable, executor, inputs and weights were shared. Both kernels used eight-byte packed reads. [Frozen protocol](protocol.json) · [Diagnostic binary and source hashes](build.json)

| Crossover | Four-output / two-output time | Faster pairs |
| --- | ---: | ---: |
| Both processes | 0.7594 | 24/24 |
| Process 1 | 0.7555 | 12/12 |
| Process 2 | 0.7681 | 12/12 |
| Two-output kernel first | 0.7619 | 12/12 |
| Four-output kernel first | 0.7594 | 12/12 |

The median time per 196 projections was 185.72 ms with two outputs and 141.18 ms with four outputs. The median paired time reduction was **24.06%**. In eight same-kernel pairs, the median absolute change was 1.76%. Across the 32 measured pairs, all 12,544 projections reproduced the reference output bits, the measured intervals recorded zero allocations and zero GC cycles, and the host reported at least 66% free memory with zero new swapouts. Both model reloads reproduced the previous study's inputs, outputs, logits, KV, token IDs and all 28 weight/scale hashes. [All paired observations](events.jsonl) · [Projection results](results.json)

The four-output kernel processes two input rows and four consecutive weight rows per call. It shares each activation vector across four outputs and keeps the four-lane FP32 accumulation and per-block scale order. The counted warm sweeps observed 301,056 two-output calls or 150,528 four-output calls. The change measures activation reuse, fewer native calls and the associated instruction scheduling together. [Candidate Go and assembly](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/a8b5067c75376e8550f4d9f4e8cfc306d8b9b5a7)

## Ordinary decode

The ordinary reference and candidate executables used their own automatic dispatch, without any capture or kernel-switch hooks. Each replay started from the same prepared checkpoint and timed seven ordinary decoder forwards. Within each wave both binaries stayed resident on the same M4, and their decode requests ran serially in counterbalanced order. The target combines two independent Llama blocks with two waves each. Throughput is aggregated across the active sessions. The time ratio is the median of within-round candidate/reference ratios. [Release and candidate build manifests](builds.json) · [Full decode results](ordinary/results.json)

| Model and block | Sessions | Release tok/s | Candidate tok/s | Paired time change | Wave time ratios | Faster rounds |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| Llama 3.2 3B, first block | 1 | 12.18 | 11.99 | +2.75% | 1.0257, 1.0626 | 2/8 |
| Llama 3.2 3B, first block | 2 | 13.80 | 15.07 | -6.36% | 0.9366, 0.9096 | 6/8 |
| Qwen2.5 0.5B | 1 | 46.76 | 46.99 | -2.02% | 1.0056, 0.9539 | 6/8 |
| Qwen2.5 0.5B | 2 | 71.53 | 71.21 | -3.21% | 0.9870, 0.9457 | 5/8 |
| Llama 3.2 3B, second block | 1 | 8.79 | 9.30 | -3.46% | 0.9585, 0.9654 | 5/8 |
| Llama 3.2 3B, second block | 2 | 13.37 | 15.06 | -5.06% | 1.0219, 0.9407 | 6/8 |
| GPT-2 | 1 | 128.17 | 124.47 | +1.41% | 1.0113, 1.0143 | 3/8 |
| GPT-2 | 2 | 175.02 | 171.50 | +4.36% | 1.0575, 1.0036 | 1/8 |

Of the 16 two-session Llama rounds, the candidate won 12 and both candidate samples beat both release samples in 11. The four wave time ratios were 0.9366, 0.9096, 1.0219, 0.9407. The target requires at least 13 wins, eight fully separated rounds, a median time ratio at most 0.995, and all four wave ratios below 1. The six one-session and other-model controls allow a median ratio up to 1.03 and wave ratios up to 1.05. The slowest single-session Llama wave took 6.26% longer. The GPT-2 two-session median rose 4.36% and one wave rose 5.75%. Both controls execute existing arithmetic in the candidate. These whole-binary measurements include run-to-run variation. [Frozen criteria](DESIGN.md)

The median allocations per seven-step replay were 14 on the release and 14 on the candidate. The corresponding byte counts were 29,568 and 29,568. All measured decoder samples reproduced reference logits, live KV, greedy token IDs, positions and workspace sizes. The candidate executor descriptor occupied 128 bytes and the released descriptor occupied 120 bytes. Sampled host free memory stayed at or above 43% across ordinary runs, with 0 new swapouts. [Acquisition order and hashes](ordinary/collection.jsonl) · [Llama first](ordinary/llama-first.jsonl) · [Qwen2.5 0.5B](ordinary/qwen.jsonl) · [Llama second](ordinary/llama-second.jsonl) · [GPT-2](ordinary/gpt2.jsonl)

The candidate's four-output route applies to an 8192-input, 3072-output native Q4 feed-forward Down matrix with four workers and two nonempty sessions that supply one row each. This includes a matching prompt tail. The timed target covers steady-state decode on Apple M4. One session, other shapes, explicit modes and portable builds use their existing arithmetic. Large-magnitude and nonfinite inputs follow the ordinary fallback. [Selection and arithmetic tests](https://github.com/RyoSpiralArchitect/sr_go_transformer/blob/a8b5067c75376e8550f4d9f4e8cfc306d8b9b5a7/cmd/monolith/q4_down_four_darwin_arm64_test.go)

## Reproduce

The archived results replay on Linux and macOS using Python's standard library.

```sh
v=validation/performance/m4-down-four-outputs-20261202
python3 -B -S "$v/assess_tiles.py"
python3 -B -S "$v/ordinary.py" score
python3 -B -S -m unittest discover -s "$v"
```

For fresh measurements, use an Apple M4, native Go 1.27.1 on PATH and a checkout containing the revisions in the protocol. Provide local snapshots matching the SHA-256 file manifests in the journals. The runner stages symlinks to the model weights. The diagnostic build uses the previous study's resident fixture. Each output directory must be new. Run the ordinary comparison after checking that the fresh projection screen passed.

```sh
out=$(mktemp -d)
v=validation/performance/m4-down-four-outputs-20261202
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/parent"
python3 -B -S "$v/measure_tiles.py" build "$out/parent/B" "$out/screen-build"
python3 -B -S "$v/measure_tiles.py" run "$LLAMA_SNAPSHOT" "$out/screen-build" "$out/screen"
python3 -B -S "$v/assess_tiles.py" "$out/screen/events.jsonl"
python3 -B -S "$v/ordinary.py" build "$out/parent/B" "$out/ordinary-builds"
python3 -B -S "$v/ordinary.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/ordinary-builds" "$out/ordinary"
python3 -B -S "$v/ordinary.py" score "$out/ordinary"
```
