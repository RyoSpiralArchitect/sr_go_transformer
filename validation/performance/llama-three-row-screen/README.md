# Three-row mixed prefill on Apple M4

**Held.** Increasing the mixed prefill limit from one row to two removed
four ticks for a pair with eight matching input IDs. In all eight timed
pairs, the leader took longer to go from its first token to its fifth.
This interval excludes the wait for the first token. Two independent Q4 screens
also missed the cost ceiling for a real-model follow-up. This archive
changes no serving code or defaults.

## When the follower catches up

The [small-model grid](boundary.txt) starts the second request after one
16-token tick. Each prompt has 64 tokens and each output has eight. For
each prefix length from 1 to 16, both input orders, both caps and one
and four workers, it compares two historical revisions. Only the later
revision can reuse a partial match. All 256 pairs matched independent
generation. The 4,096 event ticks and peak page counts match the replay.

If the follower reuses eight IDs it needs eight more rows after the
leader's first event. At one row per tick the seven intervening calls
do not suffice. At two rows per tick it emits its first token during
the fourth call. The work within those seven calls rises from 14 to
18 rows, and peak KV rises from five to six pages. With only BOS shared
the follower still needs a separate tick even at the higher limit.

## Llama 3.2 3B

The [cap screen](cap.txt) uses the same revision in both arms. D sets
`-mixed-prefill-chunk 1` and P sets it to 2. Both enable prompt sharing
with four workers, four Go Ps, Q4-mixed weights, FP16 KV, independent
reservations and no retained prefix. This is actor time from launch to
token events, excluding tokenization and HTTP. The separate numerical
run matches all 26 streams and 208 logit rows, final committed KV,
positions, tokens, text and completion against the
[admission study](../llama-partial-admission/).

Changes are medians of eight paired P/D ratios minus one. Negative
values mean less time. The leader's maximum gap is the longest wait
between successive events within each observation.

| Shared IDs | Leader first | Follower first | Faster follower | Leader eighth | Both eighth | Leader max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | +0.14% | +5.18% | 2/8 | +10.53% | +3.18% | +48.74% |
| 8 | −0.35% | −4.41% | 5/8 | +5.36% | −2.71% | +52.59% |
| 15 | −0.40% | −0.77% | 5/8 | −0.59% | −0.65% | +6.25% |
| Single | −0.33% | — | — | −0.32% | — | −6.99% |

At eight shared IDs the target was at least six faster follower starts.
The median leader span from first through eighth event rose 32.34%.
Its first four gaps together took **58.55% longer**, with zero wins.
The last three rose 1.26%. Both one and eight shared IDs missed four
conditions each. The two-row mixed Q8 route ran seven times with D and
zero times with P. Three of the first four P calls for eight shared
IDs require only one logit row. The fourth needs both. The cap trial
does not isolate the cost of the missing Q8 route from the extra work.

## Separate Q4 projections

Synthetic inputs exercise Gate, Up, Down and the attention projections.
[Screen one](split.txt) compares the existing two-row kernel R and
three-row dispatch D against H and T. [Screen two](wide.txt) tries
A, B and F against H as well. Each screen has its own balanced order and
24 timed rounds after conditioning. The reported aggregate is the sum
of four per-call times weighted by 2, 1, 2 and 2. Absolute times across
screens are not interchangeable. No model or serving speeds are inferred.

| Screen | Chosen | vs three rows D | vs two rows R | CPU vs R | Next model gate |
| --- | --- | ---: | ---: | ---: | --- |
| Split | H | −25.09% | +31.16% | +31.64% | Held |
| Wide | B | −28.54% | +16.69% | +16.28% | Held |

B beat H in 18/24 rounds with a paired elapsed ratio of 0.945781.
F's ratio was 0.945845. The predefined choice uses the smaller ratio.
This narrow difference does not establish a general advantage. B's
elapsed ratio vs R was above 1.10. Its second half, CPU and worst shape
also exceeded their ceilings. All shapes matched the output digests
across both screens. Both compilers reported zero allocations in the
separate checked calls. Neither prototype advanced to a checkpoint run.

## Reproduction

The [record](candidate.json) pins the original Go builds and
[observations](measurements.json.gz), including conditioning and
controls. The [clock file](host-coverage.json) stores relative UTC
seconds from the timed logs and the wrapper exit status. The preflight
samples have no timestamps, so the exact preflight duration cannot be
recovered. The original filenames in the plans `mixedcap-protocol.txt`
and `three-protocol.txt` correspond to `cap.txt` and `split.txt`.

Run from the repository root with Python 3.10 or later. These checks use
no weights, builds or network. A publication request via `screen.py HEAD`
must fail.

```sh
k="$PWD/validation/performance/llama-three-row-screen"
python3 -B -S -m unittest discover -s "$k"
python3 -B -S "$k/screen.py"
```

With a full checkout, use the following to reconstruct all six probes
and verify their source and binary hashes. Omit `--build` for source
verification alone. The compressed patches contain only the differences
from their recorded revisions, including the experimental assembly.
The original executables used Go 1.27.1 on Darwin arm64. The commands
below repeat only the small-model grid. No performance rerun is needed.

```sh
set -e
export GOMAXPROCS=4 CGO_ENABLED=0 HF_HUB_OFFLINE=1 GOWORK=off GOPROXY=off
unset MONOLITH_Q4_FFN_NEON MONOLITH_Q4_FFN_AVX2 MONOLITH_Q8_HEAD_AVX2 GOMEMLIMIT
work=$(mktemp -d)
for name in bits actor split wide boundary-D boundary-P; do
  python3 -B -S "$k/export_probes.py" "$name" "$work/$name" --build
done
for arm in D P; do
  (cd "$work/boundary-$arm/src" && BOUND_ARM="$arm" ../program.test \
    -test.v -test.run '^TestPrivateAdmissionBoundary$')
done
```
