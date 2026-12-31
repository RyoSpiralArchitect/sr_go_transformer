# Two overlapping Llama 3.2 3B prompts

**Candidate held.** With 63 common IDs out of 64, in-flight prefill reuse
cut the follower's wait in all 12 Apple M4 HTTP pairs. The leader also
received its first token sooner in every pair. On unrelated prompts the
median paired ratio of the largest gap between the leader's tokens was
**1.1069**, above the **1.10** limit. The largest gap across either
stream missed the same limit. Both arms completed all requests. We kept
both waves and stopped before timing 1,024-token HTTP requests.

The opt-in is off by default. See [eligibility and timing exposure](../../../docs/PREFIX_CACHE.md#in-flight-reuse)
before using it. No retained prompt cache is needed. No extra collection
delay was introduced.

## Client measurements

D is [#120 on main](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/137576f30150a4578f3e56d25a9a65979009b3a2).
P is [the opt-in implementation](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/c62ce5fe4d3990cdf988c99f7621ebad65e7fe7a)
running with `-coalesce-prefill`. Both ran the ordinary server with four
workers, four Go Ps, Q4-mixed weights, FP16 KV, a 16-row chunk and
64-row tick budget. Each client asked for eight greedy tokens over its own
loopback SSE connection. The second send followed the first by 40–60 ms,
with the first request observed in its first compute tick. We used two
fresh resident server pairs, reversed process and measurement order, and
included every timed comparison. D and P saw the same input IDs. Outputs
were checked separately on each host because the checkpoints differ.

Each first token time starts at its own request's send. Completion times
start at the first send and end at token eight. A gap is the interval
between consecutive tokens of one stream. Each time below is the median
in seconds for that arm. Each percentage is the median of paired changes,
so dividing the two column medians can give a different result.

| Host and inputs | Pairs | Leader first, D → P | Follower first, D → P | Both finished, D → P | Follower wins |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4, matching | 12 | 3.869 → 2.978 | 5.046 → 2.935 | 5.872 → 3.926 | 12/12 |
| M4, different | 8 | 3.996 → 4.377 | 5.329 → 5.896 | 6.468 → 6.883 | 3/8 |
| M4, one request | 8 | 2.540 → 2.518 | — | 3.451 → 3.215 | — |
| Intel, matching | 4 | 16.884 → 12.135 | 19.569 → 12.094 | 20.334 → 13.046 | 4/4 |
| Intel, different | 2 | 16.880 → 16.888 | 19.574 → 19.593 | 20.325 → 20.347 | 0/2 |
| Intel, one request | 2 | 9.749 → 9.772 | — | 10.447 → 10.469 | — |

| Host and inputs | Leader first | Follower first | Leader last | Both finished | Leader max gap | Overall max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M4, matching | −27.5% | −45.9% | −21.3% | −39.1% | −8.0% | −8.0% |
| M4, different | −0.5% | +4.0% | +3.6% | +3.9% | **+10.7%** | **+10.7%** |
| M4, one request | −0.9% | — | −3.7% | — | −8.2% | — |
| Intel, matching | −28.1% | −38.2% | −26.6% | −35.8% | +5.1% | +5.2% |
| Intel, different | +0.0% | +0.1% | +0.1% | +0.1% | +3.0% | +3.0% |
| Intel, one request | +0.2% | — | +0.2% | — | −3.1% | — |

The M4 one-minute load average peaked at 29.89 in DP and 7.43 in PD.
Both met the fixed AC, memory, disk and swap guards. Load was limited
before launch only. For matched inputs the follower ratios were 0.591
and 0.512. For unrelated inputs the leader maximum gap ratios were 1.129
and 1.107. The latter involved the same schedule and zero copied rows.
The observations cannot distinguish background contention from an effect
of the candidate. The Intel Core Ultra 9 285K diagnostic used four pinned
performance cores and a shorter schedule. Its two matched follower ratios
were 0.619 and 0.609. Do not compare absolute speeds between these hosts.

## Numerical and memory checks

The separate M4 actor screen holds the second request for one tick.
It measures generation from actor launch after tokenization. On matched
staggered prompts it found a 44.8% shorter follower wait in eight paired
observations, with all eight faster. Simultaneous admission and different
prompts are separate controls in [the candidate record](candidate.json).
The actor clock and the HTTP clock are independent.

Two more builds compared all 80 rows of 128,256 float32 logits and the
committed FP16 KV history through the final forward step of ten streams.
All digests, token IDs, text, completion reasons and positions matched.
Cases were AB, BA, AC, CA at 64 tokens and AB at 1,024. A and B differ
only in their last ID. A and C share only BOS.

| Matched input per client | Computed rows D → P | Copied | Ticks D → P | Allocated KV MiB D → P | Float workspace bytes, both |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 128 → 80 | 48 | 19 → 11 | 17.5 → 21 | 4,959,744 |
| 1,024 | 2,048 → 1,056 | 992 | 46 → 38 | 224 → 231 | 8,907,264 |

These are high-water marks of fresh engines. Both arms reserve the full
six or 66 pages. P holds more pages simultaneously because its decode
phases overlap. M4 peak RSS including loading was 1,967–1,993 MiB for D
and 1,967–1,981 MiB for P across the two short waves. Intel peak RSS was
2,004–2,005 and 2,007–2,008 MiB respectively. No memory saving is claimed.

## Replay offline

Run from the repository root with Python 3.10 or later. No weights,
network, compiler or running service are needed to check the archive.

```sh
kit=validation/performance/llama-inflight-prefill
python3 -B -S "$kit/audit.py"
python3 -B -S -m unittest discover -s "$kit"
```

[Protocol](protocol.txt) records the schedule and limits.
[Measurements](measurements.json.gz) hold digests, client arrival times in
nanoseconds, counters, host samples and the separate actor records. Replay
checks the previous study, host guards, exact order, accounting, storage,
outputs and complete decision. `audit.py --check-source` additionally checks
the current production files against the **measured** P at `c62ce5f`.
The later fix to count completed KV copies even on cancellation changes
the source hash. The timing results describe the original build.
`audit.py HEAD` requires all
performance criteria and matching committed sources. It rejects this
candidate even with correctly recorded misses.

### Host log coverage

The [relative sample times](host-coverage.json) were recovered from the
original local logs. Each entry binds a stage to all of its archived
host samples, including the final check. The verifier checks the interval
between samples, the minimum duration implied by serial observations,
and Go test completion or both server exits. Relative times use whole
seconds from the first M4 reading or the last Intel readiness reading.
The three-second sampling loop allows a four-second difference after
timestamp rounding. One rejected launch in the mixed head archive has
a 5.32 second interval while loading. This interval and the failure remain
visible. No completed run receives this exception.

The earlier M4 preflight logs have step numbers and measurements, but
no timestamps. The last five eligible readings can be checked. Their
16-second span cannot be independently recovered. A test's saved PASS
line is distinct from the wrapper exit code, which is available only in
some runs. Future captures should retain monotonic elapsed time through
preflight and shutdown, and the final wrapper result.

## Reproduce with local weights

Use a full checkout, Go 1.27.1, the appropriate local checkpoint in
`MODEL` and an unused directory for the commands below. Check the file
hashes under `models` in the archive and observe the [host guards](protocol.txt)
throughout. Retain all attempts. Only a host interruption permits repeating
an entire wave. Run one timed comparison at a time.

```sh
export GOMAXPROCS=4 CGO_ENABLED=0 HF_HUB_OFFLINE=1
unset MONOLITH_Q4_FFN_NEON MONOLITH_Q4_FFN_AVX2
kit="$PWD/validation/performance/llama-inflight-prefill"
work=$(mktemp -d)
mkdir "$work/bin"
for arm in D P; do
  rev=137576f30150a4578f3e56d25a9a65979009b3a2
  if [ "$arm" = P ]; then rev=c62ce5fe4d3990cdf988c99f7621ebad65e7fe7a; fi
  mkdir "$work/build-$arm"
  git archive "$rev" go.mod go.sum cmd/monolith | tar xf - -C "$work/build-$arm"
  (cd "$work/build-$arm" && go build -trimpath -buildvcs=false -o "$work/bin/$arm" ./cmd/monolith)
done
python3 -B -S "$kit/prepare.py" "$work/inputs" "$MODEL" "$work/bin/D" "$work/bin/P"
```

On M4, stage the actor timing diagnostic and both numerical builds outside
the checkout. Keep `MODEL` absolute.

```sh
export GATE_MODEL="$MODEL" CONCURRENT_INPUT="$work/inputs"
for variant in actor D P; do
  run="$work/$variant"
  python3 -B -S "$kit/stage.py" "$run" "$variant"
  (cd "$run/src" && go test -c -buildvcs=false -trimpath -o ../program.test ./cmd/monolith)
  (cd "$run/src" && CONCURRENT_PLAN="$run/plan.json" ../program.test \
    -test.v -test.timeout=2h -test.run '^TestConcurrentStudy$') > "$run/run.log"
done
```

The ordinary M4 client uses two fresh server processes per command.

```sh
python3 -B -S "$kit/stagger.py" "$MODEL" "$work/inputs" "$work/s0" "$work/bin" DP 1 0 64 > "$work/s0.jsonl"
python3 -B -S "$kit/stagger.py" "$MODEL" "$work/inputs" "$work/s1" "$work/bin" PD 1 1 64 > "$work/s1.jsonl"
```

On Intel Linux build with `GOAMD64=v1` and use the shorter schedule.
The staged launcher enables `MONOLITH_Q4_FFN_AVX2=all+attention` for both
arms and converts Linux peak RSS to bytes.

```sh
python3 -B -S "$kit/intel.py" "$work/linux"
for wave in 0 1; do
  taskset -c 0-3 nice -n 19 python3 -B -S "$work/linux/intel.py" \
    "$MODEL" "$work/inputs" "$work/w$wave" "$work/bin" "$wave" > "$work/w$wave.jsonl"
done
```
