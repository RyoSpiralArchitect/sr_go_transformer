# Direct Llama binaries against main

**The mapped comparison passed the prespecified checks.** M is the unmodified main package at `8d8f0c73`. F stages the [attention handoff](../README.md) on the grouped Gate/Up candidate at `509c08c4`. Both use an identical test-only fixture. Their executors have the normal blocking worker loop with no per-job probes, counters or arm selection. The [staging code](direct.py) inserts the candidate into a temporary copy of the monolithic Go file. It checks every source digest when replaying the builds. This follow-up does not change the default runtime.

## One dispatch for QKV through attention

The [design](protocol.md) fixes 24 adjacent pairs at the 1,024-token single-session target. Each resident keeps its four workers and decodes seven greedy steps from its own copy of an immutable FP16 KV parent. Only one resident decodes at a time. Both passes cover both orders. The 128-token single-session and 1,024-token two-session controls have eight pairs each. All runs use Apple M4, Go 1.27.1, Llama 3.2 3B and Q4-mixed. Neither clock includes prefill, token selection, hashing, model loading or workspace setup outside the forward.

| Paired F/M | Change | F wins | Pass 1 / 2 | F earlier / later |
| --- | ---: | ---: | ---: | ---: |
| Median step | −2.61% | 24/24 | −2.61 / −2.51% | −2.74 / −2.33% |
| Seven forwards | −2.38% | 23/24 | −2.51 / −2.35% | −2.38 / −1.99% |
| Maximum step | −2.29% | 21/24 | −4.20 / −1.48% | −4.20 / −1.81% |
| Process CPU | −0.34% | 15/24 | −0.34 / −0.19% | −0.35 / +0.06% |

These changes are medians of within-pair ratios minus one. The overall rate below instead divides the number of forwards by their summed elapsed time. The eight same-arm repeats ranged from −4.34% to +4.78%. CPU time was close between arms. No energy measurement was made.

| Arm | Forwards/s | Pass 1 / 2 | Steps above 100 ms | Worst, ms | CPU / wall |
| --- | ---: | ---: | ---: | ---: | ---: |
| M | 9.66 | 9.99 / 9.34 | 109/168 | 133.20 | 3.45 |
| F | 9.99 | 10.32 / 9.69 | 61/168 | 126.91 | 3.54 |

The bypass controls changed by −0.36% for one short session and −0.70% for two sessions. These changes are within the 5% regression limit. All 108 replays, including controls and warmups, matched the original logit digests, IDs, positions, KV digest and size. Each parent was unchanged. Each arm had a median of ten allocations per seven target forwards. F reuses one extra 128 KiB page in the active target workspace. This is separate from the float-buffer count.

## Memory and scope

The initial [two-model load](interrupted/journal.jsonl) stopped on swap growth before any decode. The [amendment](memory.md) shares only the 196 packed Q4 byte slices, 1,344 MiB of backing storage, between two fully separate executables. Both processes independently load and quantize the model. The [fixture](mapped.go.txt) checks all those bytes against a read-only mapping before rebinding any slice. It caps each slice at its own length. The harness unlinks the temporary file when both residents are ready. Each retains independent scale tables, Q8 weights, KV and scratch space.

The completed run stayed on AC with a minimum 43% free memory and 69,776 swap-outs throughout. Process major faults and block input counters showed no increments in any measured forward. These counters do not exclude every source of I/O. Physical sharing can affect locality and the Go heap. The result applies to this layout.

The [private heap preflight](private/settle.jsonl) expired after the [ten-minute limit](private.md). Its 119 readings showed 44–59% free memory on AC with no further swap-outs. No 60-second window met the 60% minimum. The private pair did not run, so a fixed-KV timing claim for two ordinary private heaps remains unconfirmed.

In a [separate single-resident experiment](solo/README.md) each invocation loaded a complete private model. Only the first four process pairs ran. F took less elapsed time in three and more CPU time in all four. The ninth process was blocked on memory headroom. There is no complete private-heap timing verdict. For the ordinary command line, see the [cold-process generation check](cli/README.md).

## Reproduce

From the repository root, recompute the [mapped score](result.json) from the [recorded journal](journal.jsonl.gz) without a model.

~~~sh
set -eo pipefail
D=validation/performance/m4-llama-gate-reuse
R="$D/order/residency"
Y="$R/attention/confirm"
python3 -B -S "$Y/audit.py" | cmp - "$Y/result.json"
python3 -B -S -m unittest discover -s "$D"
~~~

For a new mapped run, follow the [parent setup](../../reproduce.md) through snapshot verification, set LLAMA_SNAPSHOT to the pinned local model and OUT to the private directory containing the verified snapshots. The runner needs sufficient memory for two residents and temporary storage for the packed bytes. Keep raw model data outside the checkout.

~~~sh
P=$(mktemp -d)
ln -s "$OUT/snapshots" "$P/snapshots"
python3 -B -S "$Y/direct.py" "$P"
for arm in M F; do cmp "$P/$arm.json" "$Y/$arm.json"; done
python3 -B -S "$R/restart.py" "$P"
python3 -B -S "$Y/run.py" "$P" "$LLAMA_SNAPSHOT"
python3 -B -S "$Y/audit.py" "$P"
~~~

To reproduce the original private layout, use the [pre-mapping collector](https://github.com/RyoSpiralArchitect/sr_go_transformer/tree/88eee2245fdace17c27868da74b98098492a4f0a/validation/performance/m4-llama-gate-reuse/order/residency/attention/confirm) in a separate full source tree and use the newer memory check before measurement.

~~~sh
SRC=$(mktemp -d)
git archive 88eee2245fdace17c27868da74b98098492a4f0a | tar -xf - -C "$SRC"
P=$(mktemp -d)
ln -s "$OUT/snapshots" "$P/snapshots"
GIT_DIR=$(git rev-parse --absolute-git-dir) GIT_WORK_TREE="$SRC" \
  python3 -B -S "$SRC/$Y/direct.py" "$P"
for arm in M F; do cmp "$P/$arm.json" "$Y/interrupted/$arm.json"; done
python3 -B -S "$Y/headroom.py" "$P"
python3 -B -S "$SRC/$Y/run.py" "$P" "$LLAMA_SNAPSHOT"
python3 -B -S "$Y/audit.py" --private "$P"
~~~
