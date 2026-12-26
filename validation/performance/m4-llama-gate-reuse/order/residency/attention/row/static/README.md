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
