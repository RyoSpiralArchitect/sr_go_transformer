# Reproducing the paired stream comparison

Use Python 3.10 or later in a checkout that includes the earlier Llama
studies. The first command verifies the recorded measurements without
model weights or network access. The second checks working files. The
`HEAD` argument checks the committed files and requires a passing decision.
Both checks distinguish the historical runtime from the reviewed integration.
The integration adds the two pinned Linux-only Q8 sources and moves the
prompt-copy counter. The verifier reverses the counter change in memory and
requires the original digest. Only the original runtime was timed here.

```sh
k="$PWD/validation/performance/llama-paired-streams"
python3 -B -S -m unittest discover -s "$k"
python3 -B -S "$k/paired.py" --check-source
```

## Building

Use an Apple M4 with Go 1.27.1, the local Llama 3.2 3B checkpoint
specified by the `model` file hashes in the archive and a full checkout
containing the two recorded revisions. Set `MODEL` to an absolute path.
Run these commands from the repository root in one shell.

```sh
export GOMAXPROCS=4 CGO_ENABLED=0 HF_HUB_OFFLINE=1
unset MONOLITH_Q4_FFN_NEON MONOLITH_Q4_FFN_AVX2 GOMEMLIMIT
prev="$PWD/validation/performance/llama-inflight-prefill"
work=$(mktemp -d)
mkdir "$work/bin"
for arm in D P; do
  rev=137576f30150a4578f3e56d25a9a65979009b3a2
  if [ "$arm" = P ]; then rev=fcf9b9fb57ca0f11f3bb94c9acb8d80140c8c624; fi
  mkdir "$work/src-$arm"
  git archive "$rev" go.mod go.sum cmd/monolith | tar xf - -C "$work/src-$arm"
  (cd "$work/src-$arm" && go build -trimpath -buildvcs=false -o "$work/bin/$arm" ./cmd/monolith)
done
python3 -B -S "$prev/prepare.py" "$work/inputs" "$MODEL" "$work/bin/D" "$work/bin/P"
export GATE_MODEL="$MODEL" CONCURRENT_INPUT="$work/inputs"
for mode in bits actor; do
  run="$work/$mode"
  python3 -B -S "$k/stage_paired.py" "$run" "$mode"
  (cd "$run/src" && go test -buildvcs=false -c -trimpath -o ../program.test ./cmd/monolith)
done
```

## Conditional experiment

Keep the [order and limits](protocol.txt). Require AC power, at least
4 GiB free disk and no swapout growth. Before launch, require five
samples spanning 16 seconds with one-minute load at most 10 and
`memory_pressure -Q` at least 56%. Observe host conditions every
three seconds and at completion with the memory reading at least 42%.
Preserve every attempt. Only a host interruption permits repeating an
entire wave under restored conditions. Never replace a slow result.

First run the independent numerical probe. Require matching prompts,
answers, full logit digests, committed KV and exact schedules.
Only then run the timed actor comparison.

```sh
run="$work/bits"
(cd "$run/src" && CONCURRENT_PLAN="$run/plan.json" ../program.test -test.v \
  -test.timeout=2h -test.run '^TestConcurrentStudy$') > "$run/output.log"
```

```sh
run="$work/actor"
(cd "$run/src" && CONCURRENT_PLAN="$run/plan.json" ../program.test -test.v \
  -test.timeout=2h -test.run '^TestConcurrentStudy$') > "$run/output.log"
```

After the actor criteria pass, compare the ordinary executables.
P enables `-coalesce-prefill`. D is the unmodified reference on main.
The client starts two resident processes per wave and reverses the order
for the second. It pairs the same prompts across the two executables.
Use the same [client](../llama-inflight-prefill/stagger.py) throughout.

```sh
python3 -B -S "$prev/stagger.py" "$MODEL" "$work/inputs" "$work/s0" "$work/bin" DP 1 0 64 > "$work/s0.jsonl"
python3 -B -S "$prev/stagger.py" "$MODEL" "$work/inputs" "$work/s1" "$work/bin" PD 1 1 64 > "$work/s1.jsonl"
```

Require all short controls, including send timing, before proceeding
to 1,024. To run that separate check, use new paths `l0` and `l1` for
the server logs and JSONL files and replace only the last argument
`64` with `1024`. Keep the two lengths separate.

The archive contains complete JSON rows and corresponding host samples
without local paths, UTC timestamps, model files or server output text.
The longer study is directional because it has four matched pairs and
two single-request pairs. The code names D and P identify the arms
within this experiment only.
