# A single pending KV row on Apple M4

**Borrowing the unused Gate buffer removed the 128 KiB page allocation
and kept one join.** B passed the initial memory screen and matched
the main CLI completion byte for byte. The independent binaries missed
the two-session limit and recorded asymmetric major faults. Keep the
current default. No speed improvement is established.

The [two-session follow-up](waits/README.md) measures Go scheduler
delay, worker entry and owner joins separately, then tests fewer
projection barriers with the same single-row workspace.

The [three-head value experiment](values/README.md) keeps the
reduced number of barriers and changes how attention reads FP16
values during two-session decode. The default remains unchanged.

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

The [empty workspace check](layout.md) found 19,072 heap bytes
per new object in all six direct builds, including pinned main.
The Z struct is 40 bytes larger than main and 24 bytes smaller
than F. The 128 KiB saving applies to F's additional backing.
Main does not allocate that shadow page.

The [initial run](interrupted/result.json) includes four fresh target
workspaces. All four held 652,400 bytes of ordinary float buffers.
The first seven forwards in F allocated 4,460,000 bytes in 24
allocations. R used 4,333,024 bytes in 24 allocations. Both B and D
used 4,328,928 bytes in 23 allocations. The [memory stop](restart.md)
excludes all timings in that run. Both passes of the [completed
screen](result.json) reproduced these counts in opposite orders.
The [independent binaries](pair/result.json) also saved exactly
131,072 bytes and one allocation in each pass. The first seven
forwards used 4,459,984 bytes in 23 allocations for F and 4,328,912
in 22 for B. These first uses are warmups for the timing analysis.

## Loaded model results

Two attempts stopped on swap growth. The second stopped [before any
forward](interrupted-2/journal.jsonl). The complete [single-load
collection](single.md) ran both passes in one new resident with unused
Go memory released outside timing at cell boundaries. The runtime
source is identical in [T](T.json) and [S](S.json). Each replay owned
a fresh blocking four-worker executor, with a separate workspace for
each arm within each cell. The 200 replays used the same Llama 3.2 3B
Q4-mixed model, frozen FP16 parents and greedy inputs. Free memory
stayed at or above 42% on AC. The system swap-out counter remained at
421,740 throughout.

All 1,400 forwards matched the pinned signatures, including logits,
IDs, final positions, KV digest and bytes. All six parent checks
passed. The target recorded 113 parallel calls in every forward.
Both bypass controls recorded 225 calls and zero retained KV scratch.
The [journal](journal.jsonl.gz) includes warmups and same-arm repeats.
The [results](result.json) compare medians of within-quartet ratios
against the F handoff, with positive changes indicating higher costs.

| Arm | Step median | Seven forwards | Wins | Maximum step | Process CPU | 128 single | 1,024 dual |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R | −0.51% | +0.20% | 12/24 | +0.48% | −0.17% | +7.63% | −0.48% |
| B | −0.34% | −0.11% | 12/24 | +0.99% | +0.06% | +3.82% | +0.40% |
| D | +1.35% | +2.81% | 9/24 | +2.98% | +2.75% | −0.71% | −1.04% |

The limits in the memory screen are upper bounds on slowdown. R missed
the short control even though it bypassed this path. D exceeded the
elapsed and CPU limits. B's elapsed change was +1.75% then −3.60% by
pass and +0.54% then −3.95% when B ran before and after F. The largest
individual step was 284.37 ms in F and 290.17 ms in B. Both had
164/168 steps over 100 ms. Same-arm repeats ranged from −11.94% to
+31.99%. These results support carrying B forward for its memory
reduction. This panel has too much variation for a speed or equivalence
claim. It excludes prefill and does not measure changes versus main.

## Independent binaries

The [direct crossover](pair.md) used the original F binary and the
same B inference source as the CLI. Each binary kept its own workers,
workspaces and KV. Only the test fixture shared 1,344 MiB of
byte-verified, read-only Q4 values. One model ran at a time. All
108 replays (756 forwards) and 12 parent checks matched. AC held with
at least 43% free memory and no new swap-outs, including during loading.

| B vs F, seven forwards | Median change | B wins | Pass 1 | Pass 2 |
| --- | ---: | ---: | ---: | ---: |
| 128 tokens, one session | −0.13% | 4/8 | +6.42% | −3.33% |
| 1,024 tokens, one session | −2.66% | 14/24 | −6.93% | +1.56% |
| 1,024 tokens, two sessions | +7.45% | 3/8 | +9.94% | +1.63% |

At the target the paired median step changed by −1.50%, maximum step
by −2.89% and process CPU by +0.43%. Seven-forward changes were −2.39%
when B ran first and −3.04% when B ran second. Same-code repeats ranged
from −10.32% to +22.01%. The [results](pair/result.json) include
all ratios, pass totals and the location of every nonzero I/O counter.

| Target | Forwards/s | Pass 1 / 2 | Worst step | Steps over 100 ms |
| --- | ---: | ---: | ---: | ---: |
| F | 5.01 | 4.42 / 5.77 | 742.76 ms | 168/168 |
| B | 5.12 | 4.69 / 5.64 | 477.51 ms | 168/168 |

Only F recorded major faults. Nine were in the short control and
four at the target, including one at the slowest step. Seven of the
13 occurred during warmups. Neither arm recorded block inputs or
faults during dual decode. No samples were removed for faults.
The [full comparison](pair/journal.jsonl.gz) fails the independent
check on I/O and the 5% dual-session limit. The speed test also
requires 18/24 wins and gains in both passes. The observed target
median alone cannot support adoption.

## Does ordinary two-session attention explain the difference?

Both binaries bypass the new handoff for two sessions. B also
changes the shared KV function that both sessions use. The [isolated
comparison](dual.md) puts both implementations in one process. Its
three-head FP16 functions have the same symbol sizes as the respective
independent builds (3,776 bytes for F and 4,368 for B under `go tool
nm -size`). These are code sizes.

With the same seven pairs of layer-zero queries and two original
histories, [B changed wall time by +0.77%](dual/result.json) with
11/24 wins. The two passes gave −0.27% and +1.74%. B first gave
−1.23% and B second +0.88%. CPU time changed by +0.90%, with all
four splits between +0.68% and +0.91%. Same-code elapsed changes
ranged from −6.56% to +8.79%. No major faults, block inputs or
swap-outs were recorded. Every block matched separate per-head
attention. This does not reproduce the full 7.45% gap at layer zero.
Other layers, colder accesses and process placement remain open.

The [array specialization](static/README.md) uses lengths zero and
one to make the pending row a compile-time choice in Go. It retained
the allocation savings. Z's target median fell 1.33% with 13/24 wins,
and two-session time rose 4.35%. The two passes disagreed on the
target. The separate [load order control](reversal/interrupted/result.json)
stopped on swap growth during loading, before any replay. The
page-fault asymmetry remains unresolved.

## Correctness

The [differential checks](checks.go.txt) compare the four arms with
separate projection, rotary transforms, store and attention. They
exercise every offset in a page, both planes, two layers, a poisoned
destination, concurrent failures, rejection and retry. Each warmed
joined kernel had zero allocations in the isolated Go check. New
cache pages and the rest of the model still allocate. Both storage
types also pass the [half-code check](codes.go.txt) for all 63,488
finite encodings, including subnormals and both zero signs.

The [three direct builds](bounds.json) each passed the six boundary
cases from [the original shape check](../confirm/functional/README.md).
The fixture checks the bound method as well as scratch capacity, since
both B and D can run with no separate buffer. At four workers on a
single row the handoff ran at lengths 1,024 and 2,047 and bypassed at
1,023 and 2,048. It also bypassed at 1,024 with two workers or two rows.
All 18 logit and KV digest pairs matched the pinned main results.

The [ordinary B CLI](cli/result.json) generated 64 tokens from the
1,024-token prompt using the trained local checkpoint. Its JSON
matched the previously saved main completion byte for byte, including
text, IDs, counts and finish reason. The run stayed on AC with a
minimum 52% free and no new swap-outs. This is one exact generation
check across two dates. It supplies no paired cold timing estimate
or general language-quality result.

## First-layer page boundaries

The [isolated check](edges/result.json) uses the trained input norm,
Q4 projection weights, the actual two Q8 input rows, and the layer's
frozen FP16 history. Recomputing the final prompt K and V reproduced
the exact stored row. Each of the 24 orders ran at both positions with
32 calls per block. All four tensors and both row planes matched the
separate implementation after each block.

| Position | Old rows copied by F | B elapsed vs F | B wins | CPU vs F |
| --- | ---: | ---: | ---: | ---: |
| 1,023 | 31 (124 KiB) | −2.065% | 16/24 | −0.63% |
| 1,024 | 0 | +0.538% | 11/24 | +0.07% |

These are warm layer timings. The token, rotary angle, score stride
and loop remainder also change at this boundary. The [first probe](edges/first/journal.jsonl)
failed during setup because the Go field for evaluation documents
lacked its JSON tag. It produced no timings. The corrected probe also
checks the document count and the original prompt digest.

## Reproduction

Use the repository root and the [pinned model and snapshots](../../../../README.md).
The [protocol](protocol.md) fixes the controls and the decision rule.
Set OUT to a fresh absolute directory containing a snapshots link to
the three verified parents. Use a separate directory for each run.
Go 1.27.1 on Darwin arm64 is required to
rebuild the recorded test executable. No model is downloaded.

~~~sh
P=validation/performance/m4-llama-gate-reuse
D=$P/order/residency/attention/row
export GOMAXPROCS=4 HF_HUB_OFFLINE=1
python3 -B -S "$D/check.py"
python3 -B -S "$D/build.py" "$OUT" S
python3 -B -S "$P/order/residency/restart.py" "$OUT"
python3 -B -S "$D/panel.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/report.py" "$OUT"
~~~

Use the [single-load design](single.md) for S. The initial T collection
and its restart are preserved at `1eee1b1`. The current reader also
checks those stops. To audit the compressed evidence without a model,
run `python3 -B -S "$D/report.py"` with no output folder.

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

For the [CLI parity check](parity.md), set DIRECT to a fresh directory
and MAIN_JSON to the unmodified output from the recorded main run.
The build command validates all source digests, applies the patch,
builds the normal CLI and checks all 1,024 prompt tokens. Keep generated
text and checkpoints out of the repository.

~~~sh
for arm in R B D; do
  mkdir "$DIRECT/$arm"
  python3 -B -S "$D/parity.py" build "$arm" "$DIRECT/$arm" "$LLAMA_SNAPSHOT"
done
python3 -B -S "$D/bounds.py" "$DIRECT"
python3 -B -S "$D/parity.py" run "$DIRECT/B" "$LLAMA_SNAPSHOT" "$MAIN_JSON"
python3 -B -S "$D/parity.py" verify "$DIRECT/B/cli"
~~~

For the [first-layer boundary check](edges.md), set EDGE to a fresh
absolute directory with the same snapshots link. For the [direct
pair](pair.md), use a separate PAIR directory with the snapshots link
and the original F binary and manifest. They can be rebuilt in a fresh
folder with [direct.py](../confirm/direct.py). The pair uses a private
temporary file for the packed Q4 weights.

~~~sh
python3 -B -S "$D/edges.py" build "$EDGE"
python3 -B -S "$P/order/residency/restart.py" "$EDGE"
python3 -B -S "$D/edges.py" run "$EDGE" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/edges.py" score "$EDGE"
python3 -B -S "$D/pair.py" build "$PAIR"
python3 -B -S "$P/order/residency/restart.py" "$PAIR"
python3 -B -S "$D/pair.py" run "$PAIR" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/pair.py" score "$PAIR"
~~~

For the [two-session control](dual.md), use a fresh DUAL folder
with the same snapshots link.

~~~sh
python3 -B -S "$D/dual.py" build "$DUAL"
python3 -B -S "$P/order/residency/restart.py" "$DUAL"
python3 -B -S "$D/dual.py" run "$DUAL" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/dual.py" score "$DUAL"
~~~

The changes here are confined to validation. The default executable
does not select any of the four experimental paths.
