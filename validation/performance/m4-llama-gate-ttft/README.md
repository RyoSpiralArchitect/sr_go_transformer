# Llama 3.2 3B on Apple M4

This study measures the time to the first streamed token (TTFT) and the
interval from first to last token in a running local server. It also checks
the actual Gate, Up, Down and attention projections independently of HTTP
scheduling.

| Build | Source | Change under test |
| --- | --- | --- |
| B | [8d8f0c7](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/8d8f0c73c9d7f6b7251e8a9d2bb642a24c1a3f04) | Baseline |
| P | [8a262fc](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/8a262fcc8cab4d10b9c90caeb503f02217aab244) | Q4 prompt tiles and a new four-output expansion for two input rows |
| K | [5f932f1](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/5f932f18ee62d4d3bb97c163c4a3b6e96ae66270) | P plus three-query FP16 key and value kernels |

The comparisons use three independent sets of processes. BP isolates the
projection changes, PK isolates attention and BK measures the combined
result directly. The recorded rules are [BP](protocol-bp.txt),
[PK](protocol-pk.txt) and [BK](protocol-bk.txt). Each speed criterion uses
the median of within-pair time ratios. The before and after times in the
tables are separate medians, so dividing them can give a different result.
All changes are relative to the same Q4-mixed inference settings.

## Results

All eight timing checks in each of BP, PK and BK passed on this M4.
In the direct BK comparison, uncached 1,024-token TTFT fell 83.6% for a
single request and 84.2% for two simultaneous requests. On cached
8-token responses the interval from first to last token fell 15.6% with
one request and 20.8% with two. These results apply to the pinned model,
host, input texts and execution settings.

In the table, input, reuse and output are tokens per client. Span starts
with the first client to receive a token and ends with the last client to
finish. The largest gap is measured within a stream. The timing columns
show medians. Negative paired changes mean less time on the target
metric. For cold requests the target is TTFT. For prefix hits it is span.

### B → K

| Input | Reused | Sessions | Output | TTFT (s) | First to last (s) | Largest gap (ms) | Target metric | Paired change | Faster |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| 64 | 0 | 1 | 8 | 11.462 → 2.097 | 0.720 → 0.676 | 108.5 → 103.8 | TTFT | -81.6% | 8/8 |
| 64 | 0 | 2 | 8 | 22.095 → 4.504 | 1.001 → 1.662 | 139.6 → 119.4 | TTFT | -79.9% | 8/8 |
| 1,024 | 0 | 1 | 8 | 220.809 → 36.306 | 1.028 → 0.884 | 159.7 → 138.6 | TTFT | -83.6% | 2/2 |
| 1,024 | 0 | 2 | 8 | 368.177 → 58.208 | 6.901 → 1.886 | 167.8 → 110.5 | TTFT | -84.2% | 2/2 |
| 1,024 | 1,023 | 1 | 8 | 0.145 → 0.129 | 1.086 → 0.871 | 176.3 → 135.7 | Span | -15.6% | 15/16 |
| 1,024 | 1,023 | 2 | 8 | 0.190 → 0.150 | 1.362 → 1.127 | 206.4 → 174.8 | Span | -20.8% | 16/16 |
| 1,024 | 1,023 | 1 | 64 | 0.140 → 0.121 | 9.061 → 7.823 | 246.5 → 191.7 | Span | -11.8% | 4/4 |
| 1,024 | 1,023 | 2 | 64 | 0.182 → 0.139 | 11.706 → 8.484 | 361.1 → 155.1 | Span | -26.7% | 4/4 |

With one 1,024-token input, B then K measured 240.02 → 40.87 seconds.
The reverse order measured 31.75 seconds for K and 201.60 for B.
With 1,023 tokens already cached and 64 tokens generated, aggregate
throughput after the first token rose from 11.04 to 15.05 tokens/s on
two sessions and from 7.21 to 8.25 on one. The two-session span ratios
in the two waves were 0.6288 and 0.7648. The worst single inter-token
gap over those dual runs was 609.2 ms in B and 171.5 ms in K. Each
64-token comparison has only four pairs. These maxima are particularly
sensitive to other work on the host.

### When one stream starts later

On 64-token inputs with two empty-prefix clients, the combined generation
span **grew 19.7%** by paired median even as both clients received their
first tokens sooner. The scheduler used 11 versus 19 ticks, or the reverse,
in six of eight pairs. In B, three of eight pairs delivered one stream's
last token before the other stream's first. In K that happened five times.
The median separation between the two first tokens went from 0.43 ms to
1,019 ms. The total span includes that time.

As a follow-up, take each stream's own last arrival minus its first
arrival, then keep the larger of those two durations. This fell in all
eight pairs (median 902 → 734 ms). Barrier to the last token also fell in
all eight (22.88 → 5.10 s). These measures describe the same requests.
The original span and TTFT criteria are unchanged. The two pairs with
equal tick counts are too few to attribute the change to a specific cause.

At 1,024 tokens the two waves showed opposite admission patterns. In BK,
B used 46 ticks and K used 39. In KB, K used 46 and B used 39. Measured
as B → K, dual TTFT went from 381.12 → 60.28 seconds and from 355.24 →
56.14 seconds. The combined generation spans were 12.890 → 0.716 seconds
and 0.912 → 3.057 seconds. With just two pairs, even the direction depends
on how these spans are summarized. Their paired time ratio was 1.7042,
while the separate medians fell. The longer of the two individual stream
durations fell in both pairs. See the [matched schedule](#two-prompts-in-the-queue)
below for another view of the latency.

### Changes by stage

| Input | Reused | Sessions | Output | Target metric | BP time ratio | BP faster | PK time ratio | PK faster |
| ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| 64 | 0 | 1 | 8 | TTFT | 0.1895 | 8/8 | 0.9960 | 4/8 |
| 64 | 0 | 2 | 8 | TTFT | 0.2136 | 8/8 | 0.9889 | 5/8 |
| 1,024 | 0 | 1 | 8 | TTFT | 0.2896 | 2/2 | 0.5846 | 2/2 |
| 1,024 | 0 | 2 | 8 | TTFT | 0.2626 | 2/2 | 0.6237 | 2/2 |
| 1,024 | 1,023 | 1 | 8 | Span | 0.9816 | 10/16 | 0.9100 | 13/16 |
| 1,024 | 1,023 | 2 | 8 | Span | 0.9346 | 14/16 | 0.8219 | 15/16 |
| 1,024 | 1,023 | 1 | 64 | Span | 1.0005 | 2/4 | 0.9148 | 4/4 |
| 1,024 | 1,023 | 2 | 64 | Span | 0.9441 | 4/4 | 0.7797 | 4/4 |

The individual steps show several reversals.

- BP made paired 8-token spans faster with two sessions in 14 of 16
  comparisons. With one session the two wave ratios were 0.9573 and
  1.0075. The 64-token single-session ratio was 1.0005 across both waves.
  The paired ratio of the largest gap for 64-token dual responses was
  1.2005, even though their spans fell in all four pairs.
- PK had little consistent effect on 64-token input TTFT. The single and
  dual wave ratios started at 1.0117 and 1.0024, then fell to 0.9899 and
  0.9368. One short single request took 48.5% longer. On warm 8-token
  single responses, a majority of pairs improved with a ratio of 0.9100
  while the separate span medians moved from 806.59 to 808.57 ms. The
  slowest relative pair took 55.1% longer.
- With prefix reuse, the paired TTFT ratios for 8-token single and dual
  generation were 0.9922 and 0.9240 in BP and 0.8823 and 0.8203 in PK.
  For 64 tokens they were 1.0289 and 0.8975 in BP and 0.9533 and 0.8314
  in PK. Both build order and admission order can affect client times.
  The verifier prints TTFT, span, largest gap and time to the last token
  for every stage.

### Numerical checks

A separate replay on the real model ran 48 forward calls over 1,128 total
input rows. A 1,023-token prefix arrived in uneven chunks. The replay then
branched into single and paired generation, plus three mixed calls with
unequal row counts. Every build produced the same 55 events. They include
digests over all 128,256 logits per returned row, the appended FP16 KV
bytes across 28 layers, four checks of the complete live caches, token IDs,
positions and retained workspace capacities. The digest of this event
sequence was `f169fb7479dcb1946bd9c2a65811a4b1d32854a2eff823f5ee875d5ad8094b6a`.
The admission replay below checks the schedules separately. These checks
establish equality for the exercised Q4-mixed inputs. Quality relative to
the original BF16 model and other model families needs separate evaluation.

### Server footprint and host conditions

Across the six direct server comparisons per build, the largest retained
float workspace was 8,907,776 bytes and the largest KV allocation was
231 MiB for both B and K. The highest single-process RSS measured at
shutdown went from 2,205.6 to 2,211.4 MiB. The RSS values include the
runtime and startup. This measurement gives no evidence of an RSS saving.
Median startup including model loading was 17.45 seconds in B and 17.24
in K. The four application workers share a host with other processes.

The 18 eligible HTTP runs include 384 request groups, 576 streams and
8,640 generated tokens, including conditioning. Every client reached the
requested length. Text and ID digests matched across builds for each
input and output limit. The lowest available memory reading in these
runs was 43%, free disk reached a minimum of 7,241 MiB and the one-minute
load ranged from 4.02 to 19.49. The host checks sample roughly every
three seconds, with a final sample after shutdown.

Across the HTTP and supplementary measurements, six attempts failed a
power check, two crossed the available-memory limit and one registered
new swapouts. One server launch was deferred at 54% available memory,
below the 56% start threshold. The machine also fell below the disk
floor once during preparation, before a timed run. Each failed host check
invalidated the entire attempt. All reported pairs came from complete
runs. The archive retains the observations from the excluded attempts.

One KB run delivered all 44 request groups and both servers exited
normally before the final host sample indicated battery power. Its full
record is under `interruptions.interrupted-httpKB1-1` with
`finished: true` and `eligible: false`. Pairing that run with the
first BK wave as a sensitivity check gives a 0.1892 time ratio for
uncached single-client 1,024-token TTFT. The warm span ratios would be
0.8719 and 0.8037 for eight tokens (one and two clients), and 0.8350 and
0.6813 for 64. No part of the excluded run enters the decision.

## What changed

**Prompt work.** Gate and Up each map 3072 inputs to 8192 outputs. For
each 32-output stripe, the worker takes eight activation rows at a time
and shares the unpacked weights of two output channels across them.
Prompt Q, K, V, O and Down use the same tile at the tested widths.
A final group of up to seven inputs uses the two-row and one-row kernels.
A paired projection reads 16 packed bytes at once and uses a table of
binary16 high bytes to widen the integer codes exactly to FP32. Every
output preserves the four-lane dot order and per-block scale rounding.

**Attention.** Each group of three queries shares a KV head. Eight key
positions run in parallel while each score accumulates in ascending
dimension order. FP16 values are widened once per stripe and the weighted
sums stay in token order. Each worker borrows space for two more score
vectors from the pending logits. The original plan applies if grouping
would remove a lane or the scratch would exceed the available logits.

### Gate and Up in isolation

The fixed-input replay captures one two-session step at position 1023
in all 28 layers, including the actual intermediate vectors passed to Down.
It keeps the matrix objects, scales and input bits fixed within one process.
B and T denote the old and new four-output kernels in this replay.
After a conditioning round, ten four-call rounds alternate BTTB and TBBT.
Each sample covers every projection in its group. The two samples per
kernel are averaged within a round. Every output float is checked against
the original bits after timing.

| Workers | Group | Matrices | Old ms | New ms | Paired time ratio | Faster |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 4 | Gate + Up | 56 | 55.367 | 49.961 | 0.8979 | 10/10 |
| 4 | Down | 28 | 27.882 | 25.297 | 0.9060 | 10/10 |
| 4 | Q, K, V, O | 112 | 30.157 | 28.230 | 0.9232 | 8/10 |
| 1 | Gate + Up | 56 | 127.325 | 114.372 | 0.9016 | 10/10 |
| 1 | Down | 28 | 84.007 | 76.881 | 0.9040 | 9/10 |
| 1 | Q, K, V, O | 112 | 78.101 | 71.344 | 0.9008 | 9/10 |

The one-worker replay forces the same four-output kernel. The server
comparison uses ordinary dispatch. A single worker and a single session
are different controls. The capture patch groups KV heads during prefix
preparation, outside the timed projection replay.

### Early screens and failures

An instrumented 64-token prompt first isolated Gate + Up. Two observations
per build gave 5.72 and 5.76 seconds for the baseline Gate + Up phase,
versus 1.11 and 0.98 seconds after tiling just those projections. Total time
to first token was 11.97 and 12.08 seconds, then 8.05 and 7.24 seconds.
Tiling all eligible projections brought the two observations to 2.60 and
2.41 seconds. These are exploratory timings with instrumentation. The
ordinary client runs above determine the end-to-end comparison.

[Screen logs](screens.json.gz) retain the tile search, single- and dual-row
variants, phase timings, attention microbenchmarks and unsuccessful attempts.
The initial callback passed a pointer through an indirect call and added
one allocation. Passing the job by value restored the steady-state allocation
checks. The first tile runner missed the repository root and an exploratory
prompt search exceeded the context limit. Both failures are included.

A separate SME prototype failed exactness in three default-runtime trials.
The first mismatches were at output indices 5652, 2052 and 7476. Two
diagnostic processes with asynchronous preemption disabled completed their
checks. These observations cannot establish the cause. The production
build uses NEON and retains normal Go scheduling.

## Memory and admission order

Two simultaneous clients can reach the engine in different scheduler
ticks. In the first long dual pair B used 46 ticks and allocated 224 MiB
of KV, while P used 39 ticks and allocated 231 MiB. Both processed 2048
input tokens without a prefix hit and retained 8,907,264 bytes of float
workspace. Each Llama FP16 page holds 32 positions and occupies 3.5 MiB.
A request for 1024 input and eight output tokens reserves 33 pages.

The [admission control](protocol-admission.txt) was specified after seeing
this difference. It uses the real scheduler and a pool limited to exactly
66 pages. Both schedules start with empty caches. The test hashes each
step's logits and new KV bytes, hashes the complete live caches before
release, and records the allocation and reservation at every step.
Only the forward call is timed in this control. The client measurements
remain the source of the latency comparison.

| Second session starts | Ticks | Reserved pages at peak | Pages allocated | Peak pool | Retained float workspace | Pages still reserved at end |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| On the first tick | 39 | 66 | 66 | 231 MiB | 8,907,264 B | 0 |
| One tick later | 46 | 66 | 64 | 224 MiB | 8,907,264 B | 0 |

All three builds reproduced both rows. With simultaneous admission, each
session processes 32 rows per tick. Both need their 33rd page on the first
decode after prefill. With staggered admission, the first session starts
64 rows ahead. When it begins decoding, the second has processed 960
tokens. During seven mixed ticks each takes one row. The first request
then releases 33 pages, and the second can process its remaining 57 prompt
rows and seven decode rows using returned pages. The observed 7 MiB
difference can therefore arise from scheduling alone.

For a fixed schedule, positions, logits, incremental KV hashes, page counts,
reservations and retained float capacity agreed at every step. The final
live KV and generated tokens also agreed across schedules. All pages were
returned to the pool. Releasing a reservation does not immediately return
the process's memory to the operating system.

### Two prompts in the queue

In all four BP and PK long dual HTTP pairs the earlier build used 46
ticks and the later build used 39. The direction reversed once in BK.
The [prequeued comparison](protocol-cohort.txt) removes client arrival
skew. It starts with both tokenized prompts submitted through the normal
streaming interface. Time starts just before the engine runs and includes
worker startup. It ends on receipt of both first token events. HTTP,
tokenization and model loading are outside this interval.

| Process order | Input order | B (s) | P (s) | K (s) |
| --- | --- | ---: | ---: | ---: |
| B → P → K | A, B | 342.534 | 91.014 | 55.044 |
| K → P → B | B, A | 340.211 | 91.736 | 54.586 |

Each process used 39 ticks, 8,907,264 bytes of float workspace and 231 MiB
of KV, released both reservations and reproduced both continuations. These
six observations are a diagnostic follow-up. They do not enter the timing
criteria above.

## Controls

- Apple M4, 24 GiB, Go 1.27.1, Darwin arm64, CGO disabled. Four Go Ps
  and four engine workers. The server uses a 1152-token context, Q4-mixed
  weights, FP16 KV, a 1024 MiB KV allowance, a batch limit of two and a
  total budget of 64 rows per tick. No opt-in kernel flags are set.
- The six input hashes from the [prior Llama measurement](../m4-key-scores/llama/result.json)
  match this local BF16 snapshot. A seventh hash records the special-token
  metadata. Weights and prompt text are excluded from the receipts.
- The two input texts use the [evaluation corpus](../../quality/corpus.json).
  They share their first 1023 tokens in the long case. Greedy continuations
  use a repeat penalty of one. Each comparison starts fresh servers in both
  orders and alternates the order of the repeated requests. The two versions
  run one at a time with the other process idle during paired requests.
- Each client connects over loopback before a common barrier. TTFT runs
  from barrier release through the first complete SSE token record, including
  request handling and tokenization. Two-client TTFT takes the later of
  the two arrivals. Generation spans the earliest first token through the
  latest final token. Gaps are measured between consecutive arrivals in
  each stream and the largest gap across streams is retained per request
  group. Loading and TCP connection setup are separate.
- For the cache series the first 1024-token request starts with an empty
  prefix cache. Subsequent requests reuse exactly 1023 tokens each, including
  the partial page. The first dual request conditions the server. Each wave
  then has eight 8-token and two 64-token pairs per concurrency. The separate
  1024-token dual cold check has caching disabled. Both long series use a
  maximum of 64 prompt rows per session.
- The 64-token series uses the default 16-row chunk with caching disabled.
  Each fresh process does one conditioning request followed by four pairs
  per concurrency. All conditioning records remain in the archive.
- Starting a run required at least 56% reported available memory. During
  the run the floor was 42%. Every sample also required AC power, at least
  4 GiB free disk and no new swapouts since the first sample. This is a
  shared machine. The comparison retains slow requests, admission skew and
  changes in tick count. Small sample counts support a local decision only.

## Verify the archived results

From the repository root, with Python 3.10 or later and its standard library,
run the following commands. The first command checks output signatures,
request order, machine guards, storage bounds, all paired metrics and the
recorded criteria. The second runs the verifier's own tests.

```sh
study=validation/performance/m4-llama-gate-ttft
python3 -B -S "$study/verify.py"
python3 -B -S -m unittest discover -s "$study"
```

An archived experiment may record missed criteria with `status=candidate`.
For publication, `verify.py HEAD` requires all 24 timing checks to pass
and verifies that the committed runtime matches the selected build.
Use `verify.py --check-source` to compare a local source tree with that
build. Later runtime changes can legitimately differ from this snapshot.

[Measurements](measurements.json.gz) is a compressed JSON object. The
`builds` map contains SHA-256 digests of the binaries, production sources and
module files. The `model` map pins the local inputs. Each entry under `waves`
contains the launch and shutdown records, every client's event times in
nanoseconds relative to its barrier, server counters, and pressure samples.
The other fields contain paired capture timings, replay hashes, protocol
digests and interrupted attempts. [The decision file](decision.json) includes
checksums for the archives and reproduction files, source revisions and per-cell
results. The published HTTP script validates its arguments before starting
servers. Its scheduling and timing match the recorded driver.

## Reproduce with local weights

Run on Darwin arm64. Supply the matching local snapshot and an existing
Go module cache. These commands create scratch files under a new temporary
directory. Build all platform files together so the Go tool can select the
right sources for the target.

```sh
set -eu
study="$PWD/validation/performance/m4-llama-gate-ttft"
work=$(mktemp -d)
export GATE_MODEL=/path/to/local/snapshot
export HF_HUB_OFFLINE=1 GOPROXY=off GOTOOLCHAIN=local CGO_ENABLED=0 GOMAXPROCS=4
unset MONOLITH_Q4_FFN_NEON
python3 -B -S "$study/verify.py" --check-model "$GATE_MODEL"
mkdir "$work/bin"
for arm in B P K; do
    rev=$(python3 -B -S -c 'import json,sys; print(json.load(open(sys.argv[1]))["revisions"][sys.argv[2]])' "$study/decision.json" "$arm")
    mkdir "$work/$arm"
    git archive "$rev" go.mod go.sum cmd/monolith validation/quality/corpus.json |
        tar -x -C "$work/$arm"
    (
        cd "$work/$arm"
        go build -trimpath -buildvcs=false -o "$work/bin/$arm" ./cmd/monolith
        cp "$study/replay_test.go.txt" cmd/monolith/gate_parity_test.go
        cp "$study/admission_test.go.txt" cmd/monolith/gate_admission_test.go
        cp "$study/cohort_test.go.txt" cmd/monolith/gate_cohort_test.go
        go test -c -buildvcs=false -trimpath -o "$work/$arm.test" ./cmd/monolith
        "$work/$arm.test" -test.run '^TestGateParity$' -test.v -test.timeout=3h > "$work/$arm.log"
        grep '"phase"' "$work/$arm.log" > "$work/$arm.events"
    )
done
cmp "$work/B.events" "$work/P.events"
cmp "$work/B.events" "$work/K.events"
for run in B0 P0 K0 K1 P1 B1; do
    arm=${run%?}
    (
        cd "$work/$arm"
        GATE_DELAY=${run#?} "$work/$arm.test" -test.v -test.timeout=3h \
            -test.run '^TestGateAdmissionReplay$' > "$work/$run.log"
    )
done
for run in B0 P0 K0 K1 P1 B1; do
    arm=${run%?}
    case "$run" in
        *0) order=AB ;;
        *1) order=BA ;;
    esac
    (
        cd "$work/$arm"
        GATE_ORDER="$order" "$work/$arm.test" -test.v -test.timeout=3h \
            -test.run '^TestGateCohort$' > "$work/cohort-$run.log"
    )
done
```

To repeat the fixed-input test in the same scratch tree, run the following
commands after the replay. The callback and reference assembly are test-only.

```sh
(
    cd "$work/P"
    gzip -dc "$study/capture.patch.gz" > "$work/capture.patch"
    git apply --check "$work/capture.patch"
    git apply "$work/capture.patch"
    cp "$study/capture_test.go.txt" cmd/monolith/gate_capture_test.go
    go test -c -buildvcs=false -trimpath -o "$work/capture.test" ./cmd/monolith
    "$work/capture.test" -test.run '^TestGateCaptured$' -test.v -test.timeout=3h
)
```

The HTTP runner starts its own loopback servers. For example, the following
command runs the first direct comparison with prefix reuse. Reserve enough
time for both the empty-prefix requests and repeated generation.

```sh
mkdir "$work/httpBK0"
python3 -B -S "$study/http_probe.py" "$GATE_MODEL" validation/quality/corpus.json \
  "$work/httpBK0" "$work/bin" BK 0 cache 1024 64 > "$work/httpBK0/output.log"
```

Use a new empty directory for each run. The final five arguments select
the ordered binaries, wave number, suite, input size and maximum chunk.
Each of `BP`, `PK` and `BK` runs in wave 0, with the reversed order for
wave 1. Repeat for `cache 1024 64`, `cold 64 16` and `long 1024 64`.
The measurement driver checks text, token IDs, prefix reuse, release and
KV counters. Monitor machine conditions separately. The runner requires
no external model service and leaves the server logs in its output directory.
