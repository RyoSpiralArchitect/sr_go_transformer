# A single pending KV row on Apple M4

The [earlier handoff](../README.md) runs each lane's QKV projection,
rotary transforms, FP16 conversion and attention in a single job. It
shadows all 32 rows in the current layer's last page. One lane needs
only two heads of one new row. The three alternatives read all previous
rows from the original pages, include the pending key before softmax,
then add the pending value last. The owner writes one row only after
the four jobs have joined and the entire row has passed the original
FP16 range check.

## Storage

| Arm | Extra retained KV backing per workspace | Additional work |
| --- | ---: | --- |
| F, page | 128 KiB | Copy all prior rows in the current page |
| R, row | 4 KiB | Keep one half-precision row |
| B, borrow Gate | 0 B | Use 8 KiB of the existing 32 KiB Gate buffer |
| D, lane local | 0 B | Use a 1 KiB local array in each active lane and encode again at commit |

B stores each 16-bit code as an exact integer in a float32 slot.
It borrows the current Gate slice only while the three-query attention
group gets all its extra score vectors from Logits. Gate projection
overwrites the buffer after the join. D leaves K and V in their
original FP32 representation. Both keep invalid rows private.

On the seven positions starting at 1,024, the alternatives avoid
copying 28 × (0 + 1 + … + 6) × 4,096 = 2,408,448 bytes of old KV
payload per replay. This counts source bytes from the loop bounds.
It does not measure DRAM traffic. Workspace capacity, initial
allocations and process peak memory are separate quantities.

The [initial run](interrupted/result.json) includes four fresh target
workspaces. All four held 652,400 bytes of ordinary float buffers.
The first seven forwards in F allocated 4,460,000 bytes in 24
allocations. R used 4,333,024 bytes in 24 allocations. Both B and D
used 4,328,928 bytes in 23 allocations. The [memory stop](restart.md)
excludes all timings in that run.

## Reproduction

Use the repository root and the [pinned model and snapshots](../../../README.md).
The [protocol](protocol.md) fixes the controls and the decision rule.
Use an empty local output folder containing a snapshots link to the
three verified parents. Go 1.27.1 on Darwin arm64 is required to
rebuild the recorded test executable. No model is downloaded.

~~~sh
P=validation/performance/m4-llama-gate-reuse
D=$P/order/residency/attention/row
export GOMAXPROCS=4 HF_HUB_OFFLINE=1
python3 -B -S "$D/check.py"
python3 -B -S "$D/build.py" "$OUT"
python3 -B -S "$P/order/residency/restart.py" "$OUT"
python3 -B -S "$D/panel.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/report.py" "$OUT"
~~~

The [exporter](export.py) creates a standalone Go patch for F, R, B or
D against main at `8d8f0c73`. It includes the grouped Gate/Up change
already present on this branch and the relevant tests. Apply it only
in a fresh copy of the pinned tree. The measurement selector, per-step
counters and model fixtures are absent from this build.

~~~sh
python3 -B -S "$D/export.py" B > "$OUT/borrow.patch"
git -C "$CLEAN_MAIN" apply --check "$OUT/borrow.patch"
git -C "$CLEAN_MAIN" apply "$OUT/borrow.patch"
(cd "$CLEAN_MAIN" && go test -race -count=1 ./cmd/monolith)
~~~

The changes here are confined to validation. The default executable
does not select any of the four experimental paths.
