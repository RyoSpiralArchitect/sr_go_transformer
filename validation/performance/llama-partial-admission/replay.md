# Reproducing partial admission

Use an Apple M4 with the same local Llama 3.2 3B model files, a full
clone containing the two measured commits, Go 1.27.1 and Python 3.10 or
later. Keep both servers inside one trust boundary. The standalone
checks below do not require model weights or network access.

```sh
k="$PWD/validation/performance/llama-partial-admission"
python3 -B -S -m unittest discover -s "$k"
python3 -B -S "$k/admission.py" --check-source
```

With `HEAD` the verifier checks the committed production files and
requires every release criterion. With no flags it checks the saved
record, even after later commits change the runtime. Neither command
performs inference. Both source checks identify the original revision
or the separately pinned integration with a prompt-copy counter move
and two Linux-only Q8 files. The verifier reconstructs the measured
engine digest after reversing that move. Timings are historical.

## Build from both pinned revisions

Set `MODEL` to the absolute path of the checkpoint from the paired
stream study. Use a fresh directory on each run. Run commands from
the repository root in one shell.

```sh
export GOMAXPROCS=4 CGO_ENABLED=0 HF_HUB_OFFLINE=1
unset MONOLITH_Q4_FFN_NEON MONOLITH_Q4_FFN_AVX2 MONOLITH_Q8_HEAD_AVX2 GOMEMLIMIT
prior="$PWD/validation/performance/llama-inflight-prefill"
work=$(mktemp -d)
mkdir "$work/bin"
for arm in D P; do
  rev=3252e0a662ceb61ed0c8ac544d61f4c4a7d543b8
  if [ "$arm" = P ]; then rev=e0b473b206be6dbddb169224581a8d3711d02aea; fi
  mkdir "$work/src-$arm"
  git archive "$rev" go.mod go.sum cmd/monolith | tar xf - -C "$work/src-$arm"
  (cd "$work/src-$arm" && go build -trimpath -buildvcs=false -o "$work/bin/$arm" ./cmd/monolith)
done
python3 -B -S "$prior/prepare.py" "$work/base-inputs" "$MODEL" "$work/bin/D" "$work/bin/P"
python3 -B -S "$k/make_partial_inputs.py" "$work/base-inputs" "$work/inputs" "$MODEL" "$work/bin/D" "$work/bin/P"
cmp "$k/inputs.json" "$work/inputs/manifest.json"
for mode in D P actor; do
  run="$work/$mode"
  python3 -B -S "$k/stage_admission.py" "$run" "$mode"
  (cd "$run/src" && go test -buildvcs=false -c -trimpath -o ../program.test ./cmd/monolith)
done
```

## Ordered stages

Use the [protocol](protocol.txt) for the host checks, timing order,
counts and limits. Keep every attempt. Run only one measurement or
build at a time. Before each trial require five samples over at least
16 seconds with AC power, at least 4 GiB free disk, no increase in
swapouts, load at most 10 and `memory_pressure -Q` at least 56%.
Continue to observe AC, disk, swapouts and memory every three seconds
and at exit. Stop below 42% available memory. Clock and host sampling
are external to the commands below.

Run the two untimed numerical probes first, capturing stdout.
Compare all token, logit, position, committed KV and text digests,
including the longer prompt. Check the observed chunk sequence, mixed
head count, peak scratch and page limits, and full request release.

```sh
export GATE_MODEL="$MODEL" CONCURRENT_INPUT="$work/inputs"
for mode in D P; do
  run="$work/$mode"
  (cd "$run/src" && CONCURRENT_PLAN="$run/plan.json" ../program.test -test.v \
    -test.run '^TestConcurrentStudy$' -test.timeout=2h) > "$run/output.log"
done
```

Only after numerical success, run the timed actor. The test binary
contains both decisions, with the existing paired setting enabled in
each case. The arm is selected before admission. Its clock starts
after tokenization and spans the whole request. No logit or KV hashing
takes place in this trial.

```sh
run="$work/actor"
(cd "$run/src" && CONCURRENT_PLAN="$run/plan.json" ../program.test -test.v \
  -test.run '^TestConcurrentStudy$' -test.timeout=2h) > "$run/output.log"
```

Only after all actor criteria pass, compare ordinary clients using
the two uninstrumented server builds. Run the two waves sequentially.
Retain all streamed event times, including any late issue. Report
wave and pooled results separately. The two servers use distinct
loopback ports and independent weights, workers and memory budgets.

The [historical client](measured/admission_clients.py) is preserved to
verify the archive. For a fresh wave, keep the generated input manifest
identical to `inputs.json`. Check the per-send hashes, event order,
outputs, clocks and release counters for each wave as shown below. This
check does not score a new combined experiment or verify its host logs.

```sh
set -e
for i in 0 1; do
  python3 -B -S "$k/admission_clients.py" "$MODEL" "$work/inputs" \
    "$work/servers-$i" "$work/bin" "$i" > "$work/http-$i.log"
  python3 -B -S "$k/admission_clients.py" --verify-wave "$work/http-$i.log" "$i"
done
```

The compact archive stores parsed JSON lines with the host and
preflight samples for each stage. The verifier compares them with
the committed input and build identities and recomputes all ratios
and decisions. A new measurement needs its own record. Do not
substitute new observations into this one.
