# A zero-length array for ordinary attention

The [two-session control](../dual.md) still enters a modified shared
KV kernel, even though no lane has a pending row. Z uses Go's array
length as part of the type to specialize this case. It keeps B's
8 KiB Gate loan, one join and zero additional retained KV backing.

In the [Go delta](../pending-head.patch), a pending head is a pair
of pointers to the key and value arrays. The type constraint accepts
only arrays of length zero or one. Ordinary attention passes an empty
array. Single-token handoff supplies one element. Subtracting the
length excludes the uncommitted row from the page loop, and two
loops over the array handle its score and value. The array length
is fixed for each compiled instantiation.

## Compiled functions

The [machine check](machine.json) compares ordinary FP16 and FP32 calls
in F and Z using Go 1.27.1 for Darwin arm64. The table gives the
symbol size in bytes and the number of instructions after excluding
zero words and ARM64 NOPs. The columns have the same values in F
and Z.

| Ordinary path | FP16 bytes | FP16 instructions | FP32 bytes | FP32 instructions |
| --- | ---: | ---: | ---: | ---: |
| Shared range | 2,080 | 518 | 2,080 | 518 |
| Three heads | 3,776 | 919 | 2,816 | 698 |
| Four heads | 4,192 | 1,024 | 3,232 | 803 |

All six pairs have equal counts by mnemonic. Five pairs also have
the same mnemonic order. The three-head FP32 pair differs in order.
The raw instruction words differ in all six pairs. Operands, code
placement and time are separate checks. The measured three-head
FP16 function in B was 4,368 bytes.

## Correctness

The [route check](bounds.json) matched all six main results, including
the entry and exit boundaries, two workers and two input rows. Z uses
the same differential Go tests as B. The [specializer](../specialize.py)
checks the SHA-256 of B before applying the internal delta. It exports
a complete patch against main at `8d8f0c73` with ordinary context.
Use this export for development.

The [ordinary Z CLI](cli/result.json) used the trained local checkpoint
and the same 1,024-token prompt. Its 64-token completion matched
the saved main and B JSON byte for byte. The run stayed on AC with
at least 38% free memory and no swap-out growth. These checks cover
one prompt. They provide no cold timing comparison.

## Independent binaries

Z loaded first, then F. Both passed every identity check in the
[108 replays](journal.jsonl.gz) and all 12 parent verifications.
The first seven target forwards allocated 131,072 fewer bytes in Z
and saved one allocation in each pass. Free memory stayed at or above
43% on AC without new swap-outs. Only Z recorded major faults, all
11 in warmups. Neither binary recorded block inputs. The prior
decision rule counts I/O even in warmups.

| Z vs F | Seven forwards | Wins | Pass 1 | Pass 2 |
| --- | ---: | ---: | ---: | ---: |
| Short singleton | −0.82% | 5/8 | +0.71% | −5.40% |
| Target singleton | −1.33% | 13/24 | +1.93% | −3.73% |
| Two sessions | +4.35% | 2/8 | +6.85% | +0.21% |

Target elapsed changes were −1.44% with Z first and −0.21% with Z
second. Typical step, maximum step and CPU changed by −0.34%, −2.83%
and −0.97% in the paired medians. All 168 mixed steps per binary
exceeded 100 ms. F ran at 4.97 forwards/s and Z at 4.98, using
aggregate elapsed time. Same-code changes ranged from −13.43% to
+42.56%. The largest step in F took 357.44 ms, compared with
621.45 ms in Z. That Z step took 654.14 ms of process CPU versus
614.14 ms in F, whose wall time was 181.74 ms at the same position.
Both steps recorded zero faults and block inputs. The process CPU
counters alone cannot attribute a delay to a specific worker.

All time limits for the slowdown screen passed, but the [independent
check](result.json) remains inconclusive due to I/O. The speed test
also missed the 2% reduction, 18 wins and both-pass requirement.
There is no default change.

## Fixed-binary load order control

The [reversal](../reversal.md) kept the F and Z binaries and the
replay order fixed, loading F before Z. The host swap-out counter
rose from 494,668 to 549,712 during the second load. The guard
stopped the run before the first replay. The [interruption
record](../reversal/interrupted/result.json) keeps these load events
separate from the completed Z-first reference. No per-step I/O or
timing observation exists for the reversal. The cause of the
asymmetric major faults remains unresolved.

## Reproduction

The [predeclared design](../static.md) uses the [same two executables
procedure](../pair.md) with Z loaded first. The original F executable
and manifest must be present in a fresh PAIR directory together with
a snapshots link. Follow the [parent instructions](../README.md) for
the CLI prompt, main output, snapshots, toolchain and model. Keep the
model and completions private.

~~~sh
P=validation/performance/m4-llama-gate-reuse
D=$P/order/residency/attention/row
export GOMAXPROCS=4 HF_HUB_OFFLINE=1
python3 -B -S "$D/specialize.py" > "$OUT/static.patch"
mkdir "$DIRECT/Z"
python3 -B -S "$D/parity.py" build Z "$DIRECT/Z" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/bounds.py" "$DIRECT" Z
python3 -B -S "$D/pair.py" build "$PAIR" Z
python3 -B -S "$D/machine.py" "$PAIR"
python3 -B -S "$P/order/residency/restart.py" "$PAIR"
python3 -B -S "$D/pair.py" run "$PAIR" "$LLAMA_SNAPSHOT" Z
python3 -B -S "$D/pair.py" score "$PAIR" Z
python3 -B -S "$D/parity.py" run "$DIRECT/Z" "$LLAMA_SNAPSHOT" "$MAIN_JSON"
~~~

To audit the load stop from the archived records, run
`python3 -B -S "$D/load_order.py" stopped "$D/reversal/interrupted"`.
The regular `score` command rejects this journal. A new reversal
would require a fresh directory with identical F and Z executables,
manifests and snapshots, a fresh preflight and the `run` command
in `load_order.py` with that directory and the model path.
