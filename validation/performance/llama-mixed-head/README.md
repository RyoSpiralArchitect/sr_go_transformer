# One selected vocabulary row during two-session inference

**Archived experiment.** This PR leaves the in-flight prefill runtime unchanged.
The [candidate patch](candidate.patch.gz) is for isolated replay only.

One request is decoding. The other still has prompt rows to process.
With a one-row mixed prefill limit, each contributes one input row and
only the decoding request needs logits. The M4 candidate selects
the existing four-output Q8 kernel for that row when the head has
128,256 vocabulary entries and width 3,072, four workers are available
and the selected activations fit the ordinary FP32 path. It uses no
new persistent buffers. The single-session and two-output-row paths
keep their existing kernels. The mixed selector works independently
of `-coalesce-prefill`.

## Isolated seven-step check

The [previous comparison](../llama-inflight-prefill/) found longer
maximum gaps for unrelated prompts. It remains a held candidate. To
test the new selector separately, this experiment starts A at position
64 and C at 48. A supplies one sampled ID per step while C consumes its
next prompt token. Both caches start each sequence with the same
committed values. P uses the previous one-row head. M uses four outputs
per call. Both run in one process on the same Llama 3.2 3B model.

| Time in model calls | P | M | Median paired change | Faster |
| --- | ---: | ---: | ---: | ---: |
| Sum of seven | 639.361 ms | 589.351 ms | −8.0% | 14/16 |
| Maximum of seven | 103.311 ms | 94.664 ms | −5.5% | 11/16 |

The median time ratios for seven calls were 0.902 in PM order and 0.920
in MP order. Sampling and hashing were outside the timed interval. All
34 sequences including conditioning matched in every logit digest, the
unused cleared row, both committed KV histories and all eight generated
token IDs. The first conditioning call on P crossed position 64 and
grew four score buffers by 32 FP32 values each. Our initial accounting
check compared against the preconditioning capacity and rejected that
512-byte change. Replay checks exactly that growth on P and a constant
14,544,384 bytes of float workspace thereafter. No timing was repeated
for this correction.

The screen switches the implementation within the head function. The
final code dispatches next to the call in `prefillSelected`. The candidate
patch contains only the Go package. To time both branches, also use
`scripts/context_sweep_current.py` and its timing test from
[af7ff0a](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/af7ff0a7a9927a1c43442941482bd725e3872c36)
in a separate export. The earlier profiling script misses the mixed call.
A separate probe of that build checks
ten streams against both earlier implementations. This covers all 80
full rows of 128,256 FP32 logits, committed FP16 KV through the final
forward step, token IDs, text, usage, ticks and storage. It includes a
1,024-token pair. No timing from either probe contributes to HTTP results.

## Ordinary server comparison

The two servers use D from [merged #120](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/137576f30150a4578f3e56d25a9a65979009b3a2)
and M from [the new build](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/af7ff0a7a9927a1c43442941482bd725e3872c36).
M enables both in-flight prompt reuse and the mixed head. The existing
HTTP client labels M as P. Each paired comparison starts with cold
prompts on resident servers, Q4-mixed weights, FP16 KV, four workers,
four Go Ps and no retained prefix snapshots. The target is a follower send 40–60 ms later,
during the leader's first compute tick.
The clocks for first tokens start at each request's send. Completion
times start at the first send and end at token eight. Gaps are measured
between successive token arrivals in the same stream. Changes are medians of ratios within individual pairs.

Matched A and B share every ID except the final one. They enter decode
together under M and do **not** use the mixed head. Different A and C
share only BOS and do **not** reuse prompt rows. The single-request
control uses neither feature. The HTTP comparison tests the combined
runtime against D. It cannot attribute a matched-prompt gain to the
new head.

**The HTTP comparison failed the send window.** The reverse wave
delivered every response. One BA follower on D was sent 86.507417 ms
after the first client, outside the prescribed [40, 60) ms interval.
The leader was still computing its first tick. We retained that
observation, ran no replacement timing and stopped before the long
HTTP test. The complete comparison below is descriptive only.

| 64 input tokens | Pairs | Leader first | Follower first | Both finished | Leader max gap | Overall max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared through token 63 | 12 | −21.3% | −42.8% | −33.1% | +3.4% | −1.8% |
| Different after BOS | 8 | −10.1% | −7.0% | −5.2% | +4.2% | **+10.2%** |
| Single request | 8 | +1.7% | — | +1.3% | **+15.6%** | — |

The different-input overall gap ratio was 1.10170 and the single-stream
gap ratio was 1.15600. Both exceed the 1.10 limit. The worst individual
different-input pair reached 2.67 times the reference maximum gap.
Peak one-minute loads were 19.53 and 22.75 after launch. These results
cannot distinguish changes in host load from effects of the build.
Every recorded stream matched its token and text digests. Both servers
exited cleanly. The same 6-page reservation supported both arms. Peak
allocated KV on matched prompts was 17.5 MiB for D and 21 MiB for M.
The maximum float workspace was 4,959,744 bytes in both arms.

The first two reverse launches stopped during the second model load,
before request submission. The host memory reading fell to 41% at
39.28 and 47.84 seconds. Both interrupted attempts are in the archive
alongside the two complete waves. Only those host interruptions allowed
a restart. The [candidate record](candidate.json) keeps the send failure
and all gap misses.

## Replay

From the repository root, use Python 3.10 or later. These checks do
not require a model or network access.

```sh
k=validation/performance/llama-mixed-head
python3 -B -S "$k/mixed.py"
python3 -B -S -m unittest discover -s "$k"
```

[Protocol](protocol.txt) records both plans. [Measurements](measurements.json.gz)
include probe records, host samples, interrupted launches, binary and
model hashes, counters, request order and stream timestamps. Replay
also checks the earlier in-flight decision. `mixed.py --check-source`
exports the measured parent (`c62ce5f`) from a full clone, checks all of
its production sources and reapplies the patch in a temporary directory.
The [relative sample times](host-coverage.json) cover both interrupted
launches as well as both completed waves. The second interrupted launch
had a 5.32 s sampler interval during loading. It contributes no requests.
See the [limits of these logs](../llama-inflight-prefill#host-log-coverage).
`mixed.py HEAD`
requires a passing decision and the measured committed sources.

## Repeat with local weights

Use a full checkout, Go 1.27.1, an absolute `MODEL` path to the recorded
checkpoint and the [earlier host limits](../llama-inflight-prefill/protocol.txt).
Verify file hashes under `model` in the archive first. Keep every attempt
and run only one timed comparison at once. Require AC power, at least
4 GiB free disk, no new swapouts and a `memory_pressure -Q` reading of
at least 56% at launch and 42% throughout. Before launch also check
one-minute load at most 10 for 16 seconds. Sample during the run every
three seconds and at completion.

```sh
export GOMAXPROCS=4 CGO_ENABLED=0 HF_HUB_OFFLINE=1
unset MONOLITH_Q4_FFN_NEON MONOLITH_Q4_FFN_AVX2 GOMEMLIMIT
k="$PWD/validation/performance/llama-mixed-head"
prev="$k/../llama-inflight-prefill"
work=$(mktemp -d)
mkdir "$work/bin"
mkdir "$work/base"
git archive 137576f30150a4578f3e56d25a9a65979009b3a2 go.mod go.sum cmd/monolith | tar xf - -C "$work/base"
python3 -B -S "$k/prepare_test.py" "$work/candidate" server
(cd "$work/base" && go build -trimpath -buildvcs=false -o "$work/bin/D" ./cmd/monolith)
(cd "$work/candidate/src" && go build -trimpath -buildvcs=false -o "$work/bin/P" ./cmd/monolith)
python3 -B -S "$prev/prepare.py" "$work/inputs" "$MODEL" "$work/bin/D" "$work/bin/P"
export GATE_MODEL="$MODEL" CONCURRENT_INPUT="$work/inputs"
for mode in screen parity; do
  run="$work/$mode"
  python3 -B -S "$k/prepare_test.py" "$run" "$mode"
  (cd "$run/src" && go test -buildvcs=false -c -trimpath -o ../program.test ./cmd/monolith)
done
(cd "$work/screen/src" && ../program.test -test.v -test.timeout=2h -test.run '^TestMixedDecode$') > "$work/screen.log"
(cd "$work/parity/src" && CONCURRENT_PLAN="$work/parity/plan.json" ../program.test \
  -test.v -test.timeout=2h -test.run '^TestConcurrentStudy$') > "$work/parity.log"
```

The two test executables rebuilt byte for byte from the staged sources.
The ordinary server commands below use the original client with
unchanged order and cutoffs. Only a host interruption permits repeating
a whole wave with a fresh output directory. Evaluate both short waves
together before deciding whether to start a long comparison.

```sh
python3 -B -S "$prev/stagger.py" "$MODEL" "$work/inputs" "$work/s0" "$work/bin" DP 1 0 64 > "$work/s0.jsonl"
python3 -B -S "$prev/stagger.py" "$MODEL" "$work/inputs" "$work/s1" "$work/bin" PD 1 1 64 > "$work/s1.jsonl"
```

If and only if all short limits pass, repeat the commands with 1,024
input tokens (the final argument `1024`) and new paths for both servers
and logs. This smaller comparison is directional.
