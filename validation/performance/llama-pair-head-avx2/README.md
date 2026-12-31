# Two-row Q8 vocabulary projection on Intel

A matched pair of overlapping prompts can start decoding at the same
time. That gives the output layer two rows to project on each tick.
The new opt-in AVX2 kernel keeps four FP32 partial sums for each input
in the two halves of one register. Both halves read the same signed
weights. They reduce in the original order, then multiply by the block
scale and add separately. See [eligibility and invocation](../../../docs/Q8_INFERENCE.md#linux-amd64-paired-vocabulary-projection).

## What changed in each measurement

The host was an Intel Core Ultra 9 285K running Linux, pinned to four
performance cores with four Go Ps, four workers, Go 1.27.1, CGO disabled
and GOAMD64=v1. Each row reports medians of the two arms. Changes are
medians of ratios within a pair. The two decoder endpoints use the
same 12 pairs.

| Measurement | Before | After | Change | Faster |
| --- | ---: | ---: | ---: | ---: |
| Synthetic full-size Q8 projection | 35.779 ms | 9.717 ms | −72.9% | 12/12 |
| Seven two-row Llama forwards after the first token | 888.279 ms | 712.529 ms | −19.8% | 12/12 |
| Slowest of those seven forwards | 131.588 ms | 107.740 ms | −18.2% | 12/12 |

The [projection screen](protocol.txt) replaced only the Q8 projection
on synthetic data at the full 128,256 × 3,072 shape. Every invocation
compared all 256,512 output values to the Go result. The test also
compared one and two input rows with one and four workers.

The [separate decoder check](protocol-decode.txt) used Llama 3.2 3B,
Q4-mixed weights and FP16 KV. Within one resident test process, every
observation started from the same 63 positions in two independent
caches. Only the Q8 function changed. One greedy first token followed
the distinct last prompt IDs. We timed the next seven forward calls,
excluding sampling, hashing, prompt preparation and HTTP. Each of the
26 sequences including warmup matched on all 16 full logit digests,
both committed KV histories through position 70 and both eight-token
sequences. The workspace stayed at 8,769,024 float-buffer bytes in all
observations. This isolates the decoder effect with prompt reuse held
constant.

## Combined HTTP experiment

D used #120 main. The second server used both [in-flight prompt reuse](../llama-inflight-prefill)
and the new Q8 kernel. Both set `MONOLITH_Q4_FFN_AVX2=all+attention`.
In the archived HTTP data the second server uses the generic arm label P.
The separate projection and decoder checks above use P for Go and V
for AVX2. These three experiments use independent timing samples.

| 64-token inputs | Pairs | Leader first | Follower first | Both finished | Leader max gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Match through token 63 | 4 | 16.957 → 12.109 s | 19.802 → 12.069 s | 20.745 → 12.865 s | 142.8 → 120.6 ms |
| Different after BOS | 2 | 20.957 → 17.619 s | 24.310 → 20.325 s | 25.234 → 21.076 s | 179.3 → 145.4 ms |
| One request | 2 | 9.824 → 9.751 s | — | 10.536 → 10.453 s | 108.6 → 107.2 ms |

Matched follower waits fell by 39.0% and leader waits by 28.6% at the
paired median. Both streams finished 38.1% sooner, and the maximum gap
on the leader fell by 13.9%. Each improved in all four comparisons.
These changes include the work avoided by reusing 48 prompt rows.
Only the direct decoder check measures how much the Q8 kernel contributes.

Both short controls have very small samples. The different-input case
does not use a two-row output head or copy any prompt rows. In its first
wave the follower times were 19.581 and 19.580 seconds. In the reverse
wave D took 29.040 seconds against 21.070. That unusually slow D
observation is retained. The control cannot establish a speedup.
Peak RSS including loading was 2,004 MiB for D and 2,006–2,007 MiB for
the second server. Full independent reservations stayed at six pages.
The two simultaneous decode phases use the sixth page.

A competing job failed the idle check before the reverse wave. No model
was launched in that attempt. The archive retains the failed preflight
and both complete waves. All streamed outputs matched the prior Intel
study. These CPU results do not resolve its M4 gap misses.

## Recheck without a model

```sh
k=validation/performance/llama-pair-head-avx2
python3 -B -S "$k/study.py"
python3 -B -S -m unittest discover -s "$k"
```

[Measurements](measurements.json.gz) include event times, host samples,
counters and digests. [Decision](decision.json) records every ratio and
criterion. The verifier checks the previous checkpoint and outputs,
complete schedules, host guards, numerical checks and performance rules.
Use `--check-source` to check working files or `HEAD` to check committed
files and require a passing historical decision. Both commands identify
the exact measured source inventory or the separately pinned integration.
The latter moves one prompt-reuse counter to the point of copying. The
checker reverses that edit in memory and requires the original digest
and every other production file to match. Timings refer to the measured
revision. The integrated counter change has no new timing claim.

The [historical cost probe](measured/cost_test.go.txt) reused its output
buffer. A missed store could retain a correct value from an earlier call.
The repeat procedure below uses the [guarded probe](cost_test.go.txt)
which poisons every active output before each call and checks the prefix
and the full unused suffix afterwards. These checks stay outside the
timer. The historical measurements and decision are unchanged.

## Repeat with local weights

Use a fresh checkout with these sources. Follow the [Intel setup and host
limits](../llama-inflight-prefill/protocol.txt) and check the local
checkpoint hashes under `model` in the archive. Build D from the recorded
#120 commit and P from this checkout, using the [previous study's commands](../llama-inflight-prefill#reproduce-with-local-weights).
Set `GOAMD64=v1` before building. Keep the two binary names and prepare
the six verified inputs. Use an absolute `MODEL` path. For the two probes,
stage a temporary copy outside the checkout.

```sh
export GOAMD64=v1 CGO_ENABLED=0 HF_HUB_OFFLINE=1 GOMAXPROCS=4
k="$PWD/validation/performance/llama-pair-head-avx2"
scratch=$(mktemp -d)
mkdir -p "$scratch/cmd"
cp go.mod go.sum "$scratch/"
cp -R cmd/monolith "$scratch/cmd/"
cp "$k/cost_test.go.txt" "$scratch/cmd/monolith/q8_cost_linux_amd64_test.go"
cp "$k/decode_test.go.txt" "$scratch/cmd/monolith/paired_decode_linux_amd64_test.go"
cp "$k/../m4-llama-gate-ttft/replay_test.go.txt" "$scratch/cmd/monolith/gate_parity_test.go"
cp "$work/inputs/A64.txt" "$work/inputs/B64.txt" "$scratch/"
(
  cd "$scratch"
  go test -c -buildvcs=false -trimpath -o run.test ./cmd/monolith
  export MONOLITH_Q8_HEAD_AVX2=pair
  HEAD_COST=1 taskset -c 0-3 nice -n 19 ./run.test -test.v -test.run '^TestHeadCost$'
  MONOLITH_Q4_FFN_AVX2=all+attention GATE_MODEL="$MODEL" \
    taskset -c 0-3 nice -n 19 ./run.test -test.v -test.run '^TestAVX2PairedDecode$'
)
```

The original probes were built separately. Including both in one test
executable changes the executable hash. For HTTP, stage the ordinary
launcher below and repeat the two Linux waves using its `intel.py`.
The launcher supplies the Q8 flag to P only.

```sh
python3 -B -S "$k/study.py" --stage "$work/intel-head"
for wave in 0 1; do
  taskset -c 0-3 nice -n 19 python3 -B -S "$work/intel-head/intel.py" \
    "$MODEL" "$work/inputs" "$work/head-$wave" "$work/bin" "$wave" > "$work/head-$wave.jsonl"
done
```
