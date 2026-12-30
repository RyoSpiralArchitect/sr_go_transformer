# Experimental packed Q4 inference

`-weight-format q4` keeps supported HF matrices in four-bit blocks and uses a
shared 2 KiB table to decode pairs of weights. It is an opt-in memory/throughput
tradeoff. **It changes outputs substantially on some models.** FP32 is still
the default; Q8 is the more conservative quantized option.
For a measured middle ground, [mixed Q4/Q8](QUALITY_INFERENCE.md) protects
embeddings/output heads with Q8 while retaining Q4 projections.
Exact-preserving [paired-block kernel measurements](INFERENCE_PERFORMANCE.md#complete-blocks-for-paired-rows)
cover concurrent inference; they do not undo the quantization error relative to FP32.

```sh
go run ./cmd/monolith infer local -repo Qwen/Qwen2.5-1.5B-Instruct \
  -revision 989aa7980e4cf806f80c7fef2b1adb7bc71aa306 \
  -download-mib 4096 -weight-format q4 -weight-mib 900 -context 128 \
  check -json
HF_HUB_OFFLINE=1 go run ./cmd/monolith infer local -repo Qwen/Qwen2.5-1.5B-Instruct \
  -revision 989aa7980e4cf806f80c7fef2b1adb7bc71aa306 \
  -download-mib 4096 -weight-format q4 -weight-mib 900 -context 128 \
  generate -chat -prompt 'Write one short sentence about cats.' \
  -max-tokens 16 -temperature 0 -repeat-penalty 1
```

Put source flags before the action. Direct `-hf-model` commands also accept
`-weight-format q4`. The architecture profiles and eight-billion-parameter HF
ceiling are unchanged. Native checkpoints/training reject this flag. This is
not a GPTQ, AWQ, GGUF or prequantized Safetensors importer.

## Layout and Go execution

Each output row has independent blocks of at most 64 weights. A block has
one FP32 scale, approximately `max(abs(weight))/7`, and signed integers in
[-7, 7]. Rounding uses nearest integer with ties away from zero. Two values
share a byte, low nibble first. An odd-width row has one unused zero nibble;
padding never crosses a row. Subnormal and extreme finite weights are handled
explicitly. A full block uses 36 bytes, versus 68 for Q8 and 256 for FP32.

Token embeddings, tied or separate output heads and attention/MLP matrices
use Q4. Normalization weights, biases and GPT-2 position embeddings stay FP32.
The same is true of activations, ordinary accumulation, RoPE and KV storage.
`weight_bytes` includes scales, row padding and the remaining FP32 weights.

The loader writes directly into packed destinations with the same bounded
64 KiB reader and 256-byte conversion block as Q8. GPT-2 transposition and QKV
splitting use two streamed reads. There is no full floating-point duplicate
and no model-sized temporary integer buffer. Quantization runs at every load;
cached source files and download sizes do not shrink. Keep source files
immutable while loading.

The portable kernel shares a read-only `[256][2]float32` decode table across engines.
It consumes two packed bytes at a time and reuses four decoded values across
up to four prompt/session rows. Two/three-row remainders also share each decode
across a pair; only an odd final row runs alone. That odd row uses fixed
offsets for complete 64-weight blocks, preserving its accumulation order.
The [single-row comparison](INFERENCE_PERFORMANCE.md#complete-q4-blocks-for-single-rows)
records the exact-output tests and measurements. The
[short-batch comparison](INFERENCE_PERFORMANCE.md#sharing-q4-weights-across-short-batches)
records exact-output checks and a bounded 7B timing comparison.
Independent output tiles go to the existing
fixed Go workers, which join before the next layer reuses the workspace.
The read-only table is allocated once. A warmed fixed-worker projection reuses
its dispatch state and writes directly to the output.

Reduction order is fixed across worker counts and batch shapes. The conservative
Q8 activation threshold also selects a per-row FP64 accumulation fallback for
Q4 when unusually large values could overflow an unscaled block partial sum.
This avoids changing ordinary rows merely because a neighboring row is extreme.

`-weight-mib` limits selected weight payload before allocation/download. It
does not limit process RSS: the shared table, runtime, allocator, tokenizer,
metadata, scratch, RoPE and session KV are additional. Session/workspace guards
and cancellation ownership remain in force.

## Validation

Tests cover all packed byte values, odd widths and partial blocks, streamed
reader boundaries, finite extremes, independent FP64 dot products, exact
worker/batch invariance, all supported F32/F16/BF16 profile fixtures, GPT-2
transpose/split, tied/separate heads, exact budgets, offline source reuse,
cancellation and independently closed engines sharing one immutable model.
Q4 logits are compared to reconstructed Q4 weights, not required to equal FP32.

The offline real-model probe records FP32/Q8/Q4 logits at identical prefixes,
then records independent eight-token greedy continuations. Within each format,
CLI, HTTP and concurrent SSE must agree. These short probes measure numerical
and transport behavior, not perplexity or general language quality.

```sh
CGO_ENABLED=0 go build -trimpath -o monolith ./cmd/monolith
go build -o runs/loadtest ./tools/loadtest
python3 -S scripts/q8_reference.py --model PATH_TO_PINNED_MODEL --id gpt2 \
  --binary ./monolith --loadtest runs/loadtest --formats f32 q8 q4 \
  --output runs/q4-gpt2.json
GOMAXPROCS=4 go test ./cmd/monolith -run '^$' -bench '^BenchmarkQ4Linear$' \
  -benchmem -benchtime=250ms -count=3 -cpu=4
```

The script validates source hashes against `validation/hf/model-profiles.json`,
forces offline execution and rotates format order over three trials. Each
fresh server uses four threads/workers, context 128, batch 2, queue 4, KV 32 MiB,
prefill chunk 8, mixed chunk 4 and token budget 16. Two warmup requests precede
eight measured requests at concurrency 2, each generating eight tokens.
RSS is one post-warmup observation per server, not a peak. Startup includes
loading and quantization; the OS file cache is uncontrolled.

The initial GPT-2 probe showed severe drift: both tested next-token argmax IDs
changed; generated text included repeated words. Use FP32/Q8 when this tradeoff
is unsuitable. A throughput improvement does not establish acceptable quality.

## Measured GPT-2 example

On Apple M4 / 24 GiB / Go 1.27.1, with the settings above, three-trial
medians (throughput ranges in parentheses) were:

| Format | Weight payload, bytes | Post-warmup RSS, MiB | Aggregate tokens/s | Startup, s |
| --- | ---: | ---: | ---: | ---: |
| f32 | 497,759,232 | 507.1 | 15.12 (11.14–16.03) | 0.541 |
| q8 | 134,883,888 | 161.8 | 18.63 (18.61–19.68) | 1.110 |
| q4 | 73,117,872 | 101.8 | 21.66 (21.63–22.32) | 1.169 |

These are mixed prefill/decode request measurements, not an isolated decode
kernel. Q4 used about 46% less weight payload than Q8 and its median throughput
was about 16% higher in this workload. Desktop activity, thermal state and
file cache were uncontrolled; timings, especially FP32, varied noticeably.
The comparison includes different quantized numerical results and is not a
measurement of the lookup table alone.

[Raw GPT-2 receipt](../validation/q4/gpt2-offline.json) records source revisions,
file hashes, binary/source/script hashes, logits differences, continuations,
request outcomes, resource drain and clean shutdown for every trial.
[Environment](../validation/q4/environment.json) identifies the implementation
and host. GPT-2's two next-token KL(FP32 || Q4) values were about 3.91 and 4.17,
versus 0.0147 and 0.0124 for Q8: the memory/speed benefit comes with material
degradation on these inputs.

## Measured Qwen2.5 1.5B example

The same probe and binary also ran the pinned 1,543,714,304-parameter
Qwen2.5-1.5B-Instruct model, revision
`989aa7980e4cf806f80c7fef2b1adb7bc71aa306`, using its existing local source files.
No new model download or provider inference was used for either probe.

| Format | Weight payload, bytes | Post-warmup RSS, GiB | Aggregate tokens/s | Startup, s |
| --- | ---: | ---: | ---: | ---: |
| f32 | 6,174,857,216 | 5.814 | 1.215 (0.697–1.372) | 3.768 |
| q8 | 1,640,622,080 | 1.553 | 1.616 (1.493–1.717) | 10.386 |
| q4 | 868,837,376 | 0.865 | 1.773 (1.575–2.054) | 8.940 |

Q4 reduced weight payload by about 47% and observed RSS by about 44% relative
to Q8. Median throughput was about 10% higher, but the trial ranges overlap;
this does not establish a consistent speedup. FP32 timings were particularly
variable. Q4 startup was faster than Q8 in this run but still slower than FP32;
packing/quantization has a load-time cost.

Both initial argmax IDs matched FP32, but both independent eight-token
continuations changed. For the cat prompt, FP32/Q8 produced
`Cats are known for their independent nature`, while Q4 produced
`Cats are known for their independence and`. The two next-token KL(FP32 || Q4)
values were about 0.373 and 0.0399; maximum logit errors were 5.71 and 7.15.
This is numerical drift, not evidence of preserved task quality.

[Raw Qwen receipt](../validation/q4/qwen25-1.5b-offline.json) includes all nine
server trials. Every format/trial completed eight requests and 64 token events,
released admission and KV reservations, and shut down cleanly. CLI, HTTP and
concurrent SSE matched within each format in the first trial.
The 1.5B run does not validate arbitrary models up to the structural 8B ceiling.

## Projection kernel measurements

The same host and source produced these medians for an 8,960 × 1,536 linear
projection with four fixed workers (milliseconds per call, three samples):

| Input rows | FP32 | Q8 | Q4 |
| ---: | ---: | ---: | ---: |
| 1 | 3.186 | 1.347 | 1.478 |
| 4 | 3.850 | 3.882 | 2.994 |
| 16 | 15.024 | 15.519 | 11.959 |

Q4 was about 10% slower than Q8 for the single-row kernel, while four and
sixteen rows benefited from sharing pair decodes. This is a memory tradeoff
with workload-dependent speed, not a universal decode improvement.
[Raw kernel samples](../validation/q4/kernels.txt) also include 3,072 × 768
projections. The Q4 benchmark reports 112 B and one callback allocation per
call; it does not allocate a table per token. Timings do not isolate table
lookup from weight compression, packing and arithmetic changes.

The general Darwin arm64 kernel for aligned two-row Q4 projections processes two output
channels per activation load. Each output keeps its original
four accumulators and block order. A pinned Llama 3.2 3B Q4-mixed
run on Apple M4 recorded 27–28% shorter two-session decode in a
balanced comparison with the previous kernel. The same probe
checked one-session decode and both two-row prefill shapes.
[Model measurements and controls](../validation/performance/q4-projection-20261112/).

### Apple Silicon Q4 projections

Ordinary Darwin arm64 builds automatically select NEON for Q4 layer matrices
with at least 768 input columns, a width divisible by 64, and at least 128
output rows. Selection covers rotary-model Q/K/V/O and Gate/Up/Down, plus
GPT-2's split attention and its two GELU MLP projections. One input row shares
an activation load across four outputs. Two input rows share the packed
weight expansion across both sessions. A two-token prefill can also use the
two-row kernel. Each output retains its four FP32 accumulators and block-scale
rounding. Incomplete output tiles use Go. The automatic path checks the input
range and preserves Go's existing handling of large values, infinities and NaNs.

Set `MONOLITH_Q4_FFN_NEON` before starting the CLI or server to choose a mode.

| Setting | Q4 attention | Gated Q4 FFN | GPT-2 Q4 MLP |
| --- | --- | --- | --- |
| Unset (automatic) | One or two rows, plus selected prompt shapes | One or two rows, plus selected prompt shapes | One or two rows, plus selected prompt shapes |
| `0` | Go | Go | Go |
| `1` | Go | Two rows | Go |
| `all` | Go | One or two rows | Go |
| `all+attention` | One or two rows | One or two rows | Go |

The minimum matrix size applies to automatic selection. The named opt-ins
keep their existing aligned-width behavior, including for smaller projections.
An explicitly empty or unknown setting uses Go for Q4. Q4 vocabulary heads
also use Go. With Q4-mixed, a large Q8 vocabulary head can select its own
NEON kernel regardless of the Q4 setting. Build with `-tags=purego` for the
portable implementation throughout, including when debugging per-site FMA
selection. Automatic Q4 selection requires the usual fused multiply-add behavior.

#### Llama prompt processing and first-token latency

With three or more input rows, automatic Q4 projection dispatch uses the
matrix dimensions. The table shows where the eligible shapes occur in
Llama 3.2 3B. Other models can use the same kernels for matching layer
projections. For example, GPT-2 with `n_embd=3072` and `n_inner=8192`
matches both MLP shapes.

| Projection | Shape |
| --- | --- |
| Gate, Up | 3072 → 8192 |
| Down | 8192 → 3072 |
| Q, O | 3072 → 3072 |
| K, V | 3072 → 1024 |

A worker owns a stripe of 32 outputs and applies each pair of packed weight
rows to eight prompt rows at a time. Two-row and single-row kernels finish
the tail. Gate and Up still produce separate results. No expanded weight
matrix or extra activation buffer is retained. The four-output kernel used
by pairs now reads 16 packed bytes at once. Each signed nibble is exactly
representable in binary16. A table supplies its high byte and the kernel
widens to FP32 before the first multiply. Accumulation and block scaling
keep their original FP32 order.

With FP16 KV, the rotary 3072/8192 shape with 24 query heads, 8 KV heads
and native Q4 queries can also read a page once per group of three queries.
The kernel works across eight key positions in parallel, visits dimensions
in order and applies values in token order. Each worker borrows two score
vectors from its slice of the pending logits. If the vectors do not fit or
grouping would remove a lane, the original attention plan stays in use.

No tuning flags are required. The server still defaults to 16 prompt rows
per session per tick, subject to the batch budget and mixed-decode limit.
The [M4 first-token study](../validation/performance/m4-llama-gate-ttft/)
compares 16- and 64-row settings on different prompt lengths, starting with
empty prefixes and then timing generation with a shared prefix.

#### Earlier measurements

The [ordinary M4 comparison](../validation/performance/m4-q4-dot-20261202/)
covers Llama 3.2 3B, Qwen2.5 0.5B and GPT-2, with one or two sessions. Earlier
experiments measured [two-row FFN](../validation/performance/q4-ffn-neon-20261122/),
[single-row FFN](../validation/performance/q4-ffn-single-neon-20261124/) and
[attention versus FFN only](../validation/performance/q4-attention-neon-20261124/).

A narrower [M4 experiment on two-session Down projections](../validation/performance/m4-q4-down-20261202/)
tested 16-byte packed loads for the 8192→3072 matrix in Llama 3.2 3B.
With four workers, the candidate took 1.94% longer per paired decode round
at the median and won 7 of 16 rounds. Selecting only the load kernel in the
same executable favored 16-byte reads in 6 of 8 synthetic projection rounds,
with time ratios ranging from 0.560 to 1.371. That experiment retained
eight-byte reads for these projections.

A subsequent [same-process replay on real Llama Down inputs](../validation/performance/m4-real-down-20261202/)
held all 196 activation pairs and the 28 layers' packed weights and scales fixed.
Sixteen-byte reads shortened the median paired time by 0.22% and won 14 of 24
pairs. The eight same-width controls had a median absolute time change of 1.45%.

On the same Llama inputs, computing four Down output channels per native call kept eight-byte reads and shortened projection time by 24.06% at the paired median (24/24 faster). Across the ordinary two-session decode blocks, the candidate took 6.19% less time at the paired median. The candidate won 12 of 16 rounds against a minimum of 13. One single-session Llama wave and the GPT-2 two-session control also exceeded their slowdown limits. That study retained its two-output kernel and compact executor. [Four-output study](../validation/performance/m4-down-four-outputs-20261202/)

In automatic mode, four workers use a four-output NEON kernel for gated FFN
projections when two nonempty sessions each contribute one row, model width
is 3072 and FFN width is 8192. Gate and Up share the same kernel as Down.
The Go executor occupies 120 bytes. On Apple M4, two-session Llama 3.2 3B
Q4-mixed throughput rose from 13.17 to 15.28 aggregate tokens/s. The paired
median decode time fell 13.96%, and all 16 rounds favored the new kernel.
[Model measurements and selection tests](../validation/performance/m4-compact-down-four-20261202/)

Automatic Darwin arm64 dispatch also uses four-output tiles for Q, K, V and O when the compact FFN batch above has KV width 1024 and eligible native Q4 matrices. Q, K and V share a single input range check. O checks its own input. On Apple M4 this increased two-session aggregate throughput from 14.12 to 16.06 tokens/s on the Llama 3.2 3B decoder, with 13 of 16 faster rounds. [Attention study](../validation/performance/m4-compact-attention-20261202/)

### Linux amd64 Q4 projections

Linux amd64 accepts three values for `MONOLITH_Q4_FFN_AVX2` at CLI or server startup.

| Setting | Q4 Gate, Up and Down in gated models | Q4 attention projections |
| --- | --- | --- |
| `1` | Two input rows | Portable Go |
| `all` | One or two input rows | Portable Go |
| `all+attention` | One or two input rows | One or two input rows |

GPT-2 uses its Go MLP in all modes. Its split Q/K/V and transposed O become
eligible with `all+attention`. In a custom Linux build whose Go compiler fuses
FP32 multiply-adds (tested with Go 1.27.1 and `GOAMD64=v3`), the two expanded
modes use each Q4 input row's single-row rounding in any batch. The preceding
release and `1` can round a multi-row block scale differently on those builds.

The ordinary binary targets GOAMD64=v1 and checks AVX2 and operating-system
support for saving YMM registers. The single-input kernel reads each group of
four activations once for four output channels. It retains the paired Go
kernel's block-scale rounding. Unset switches, CPUs without AVX2 and
`-tags=purego` use Go. Partial input blocks, remaining output channels and
wide accumulation use their usual fallback. With Q4-mixed, the vocabulary
head uses Q8. The [two-row FFN baseline](../validation/performance/q4-ffn-avx2-20261122/)
and the [three-mode Intel comparison](../validation/performance/q4-intel-avx2-20261125/)
include the model revisions, core affinity and numerical checks.

## Experiment boundary

We explored activation-dependent bit-plane lookup tables, motivated by the
[T-MAC paper](https://arxiv.org/abs/2407.00088). In local portable-Go prototypes,
building/referencing those tables did not beat Q8 consistently. The shipped
kernel instead uses a small, fixed table to decode packed pairs and retains
floating-point multiplication. It is not T-MAC's algorithm or SIMD backend,
and none of that paper's speedup claims apply here.
