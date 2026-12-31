# Sharing the last prompt chunk on Apple M4

**Held at the actor check.** The final-chunk split brought the follower's
first token forward in all eight matched pairs. Two unrelated-prompt gap
limits failed. We stopped before the ordinary HTTP comparison. This
directory preserves the implementation, tests and measurements as an
experiment. The serving code remains at the [parent study](../llama-inflight-prefill/).

## What changed

P enables the parent's in-flight prefill option. On two equal-length
prompts it can compute equal chunks once until either request needs
logits. T also splits two aligned final chunks of at least 16 rows when
all IDs through the penultimate position match. The actor computes the
common rows once, copies their committed KV into the other request's own
pages, and leaves each final ID to its own logit row on the next tick.
The final IDs may differ. There is no sharing of output tokens or random
state. The option assumes one trust boundary because timing can reveal
a prefix match. No retained prefix snapshot was enabled.

### Fixed last 16 positions

We reset two independent caches to the same 48 committed positions.
All four variants used the same model in one process. Two input orders
each covered four balanced rounds after conditioning. The timer includes
the forward calls and KV copy. It excludes sampling, request scheduling
and network time. Every comparison reproduced the first token, logits
and committed KV. Times are medians. Changes are medians of paired
ratios. See [the design](suffix-protocol.txt).

| Arm | Shared rows | Remaining per request | Time | Paired change | Faster |
| --- | ---: | ---: | ---: | ---: | ---: |
| P | 0 | 16 | 1,039.44 ms | Reference | — |
| E | 8 | 8 | 828.57 ms | −19.5% | 8/8 |
| Q | 12 | 4 | 782.59 ms | −27.8% | 8/8 |
| T | 15 | 1 | 730.31 ms | −30.9% | 8/8 |

The median T copy took 0.066 ms. Its paired ratios were 0.690 in AB order
and 0.693 in BA order. T qualified for the actor test.

### Actor with one tick between admissions

Each observation used a new engine and two prepared requests on the
same Llama 3.2 3B model. We measured from actor launch to each token
event. Both arms enable the parent's reuse path. The treatment switch
only controls splitting the last chunk. A and B have 63 common IDs.
A and C share only BOS. Each response contains eight tokens.

| 64 input tokens | Pairs | Leader first | Follower first | Both eighth tokens | Leader max gap | Either max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Matched, staggered | 8 | −17.1% | −17.1% | −14.4% | −4.1% | −4.1% |
| Different, staggered | 4 | −4.5% | −1.7% | +0.9% | **+26.8%** | **+23.7%** |
| Matched, simultaneous diagnostic | 2 | −16.3% | −16.3% | −9.9% | +13.9% | +13.9% |

In staggered matches the follower's first event moved from 2,201.2 to
1,876.1 ms, and the later eighth event from 2,855.2 to 2,531.5 ms.
The first and last events of both requests improved in 8/8 pairs.
For unrelated prompts the first chunk already differs and neither arm
takes the new branch. Both compute 128 rows over 19 ticks, yet both gap
ratios exceed 1.10. The simultaneous diagnostic is outside the decision.

### Identical-setting control

We left the [decision](candidate.json) unchanged and ran an independent
[negative control](placebo-protocol.txt) on the unrelated prompts.
Every observation used the same executable and P setting. We changed
only receipt labels X and Y in a crossed order. In 5 of 12 pairs the
second-to-first ratio of the maximum leader gap was outside [0.90, 1.10].
Its median was 1.003. The three four-pair blocks gave Y/X medians of
0.854, 0.993 and 0.930. These data show variation with identical settings.
They do not identify the cause of the earlier gap misses.

## Exactness and memory

Independent probes compared T with D and P from the previous study.
All 80 rows of 128,256 float32 logits, committed FP16 KV digests, token
IDs, text and final positions matched over 10 streams. The probes cover
AB, BA, AC, CA at 64 tokens and AB at 1,024. Timing a 1,024-token HTTP
request remains outside this evidence.

| Matched input per client | Computed rows P → T | Copied P → T | Ticks P → T | Peak rows P → T | KV MiB both | Float scratch bytes P → T |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 80 → 65 | 48 → 63 | 11 → 12 | 32 → 16 | 21 | 4,959,744 → 2,993,664 |
| 1,024 | 1,056 → 1,025 | 992 → 1,023 | 38 → 39 | 64 → 64 | 231 | 8,907,264 → 8,907,264 |

These are high-water marks of fresh engines. A resident engine can retain
larger buffers from earlier requests. D uses 17.5 and 224 MiB of KV
at these lengths. All arms reserve the same six or 66 pages.

## Replay

From the repository root with Python 3.10 or later, the offline checks
require no weights or network access. The second command also rebuilds
the candidate source manifest on the exact parent runtime. A publication
check using `suffix.py HEAD` must reject the two failed controls.

```sh
k="$PWD/validation/performance/llama-prompt-suffix"
python3 -B -S -m unittest discover -s "$k"
python3 -B -S "$k/suffix.py" --check-source
```

For a fresh experiment use a full checkout, Go 1.27.1, the local
checkpoint matching `model` in the archive and the same host conditions.
Check AC, at least 4 GiB free disk, no swapout growth and a
`memory_pressure -Q` reading of at least 56% before launch and 42% during
each run. Observe one-minute load at most 10 for 16 seconds before launch.
Sample the host every three seconds and at completion. Retain every
attempt. Run only one timed comparison at once. Follow the
[conditional sequence](protocol.txt). This archive ended before HTTP.
Fresh probes save elapsed preflight times and exit codes. The historical
logs support checking sample continuity and Go completion during each
test. The original preflight readings have no timestamps.

```sh
set -e
export GOMAXPROCS=4 CGO_ENABLED=0 HF_HUB_OFFLINE=1
unset MONOLITH_Q4_FFN_NEON MONOLITH_Q4_FFN_AVX2 MONOLITH_Q8_HEAD_AVX2 GOMEMLIMIT
prev="$PWD/validation/performance/llama-inflight-prefill"
work=$(mktemp -d)
mkdir "$work/base"
git archive 137576f30150a4578f3e56d25a9a65979009b3a2 go.mod go.sum cmd/monolith | tar xf - -C "$work/base"
(cd "$work/base" && go build -trimpath -buildvcs=false -o ../D ./cmd/monolith)
python3 -B -S "$k/stage_suffix.py" "$work/server" server
(cd "$work/server/src" && go build -trimpath -buildvcs=false -o ../../T ./cmd/monolith)
python3 -B -S "$prev/prepare.py" "$work/inputs" "$MODEL" "$work/D" "$work/T"
export GATE_MODEL="$MODEL" CONCURRENT_INPUT="$work/inputs"
for mode in screen bits actor; do
  run="$work/$mode"
  python3 -B -S "$k/stage_suffix.py" "$run" "$mode"
  (cd "$run/src" && go test -buildvcs=false -c -trimpath -o ../program.test ./cmd/monolith)
done
python3 -B -S "$k/fresh.py" "$work" screen
python3 -B -S "$k/fresh.py" "$work" bits
python3 -B -S "$k/fresh.py" "$work" actor
```

Each command reads its own new log under `$work/run-*` and verifies the
preceding logs before launching. The screen must select T. The bits probe
must match the archived numerical reference. A successful actor run can
advance to the separate HTTP protocol. Only an **actor exit of 3** means
the speed controls failed and permits the optional same-setting test.
For all other errors stop and preserve the attempt.

```sh
python3 -B -S "$k/fresh.py" "$work" control
```

All three test executables and the uninstrumented server rebuilt byte
for byte from these exports. The actor and probe revisions are recorded
separately from the runtime hashes. No server timings are included.
