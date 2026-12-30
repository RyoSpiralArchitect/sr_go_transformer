# Empty Go workspace allocations

B and Z borrow existing storage. They still need a bound function
and four error indices. Does the additional metadata move the
workspace into a larger Go heap size class?

The [allocation check](workspace_class.go.txt) uses the direct builds,
including pinned main (M) and the previous page implementation (F).
It forces each empty workspace to escape by retaining the pointers
in a package-level array. No page, tensor, model, method value or
scratch buffer is initialized. The probe reads the struct size using
`reflect` and measures the changes in Go's `TotalAlloc` and `Mallocs`
counters. It tests five rounds of 128 fresh pointers per build. Each
round has a control which stores the same previously allocated
pointer 128 times. The probe runs on one P and forces collection
outside the intervals.

| Direct build | Struct bytes | Heap bytes per fresh object | Separate retained KV backing after first eligible use |
| --- | ---: | ---: | ---: |
| M, main | 18,808 | 19,072 | 0 |
| F, page | 18,872 | 19,072 | 131,072 |
| R, row | 18,872 | 19,072 | 4,096 |
| B, Gate | 18,848 | 19,072 | 0 |
| D, local | 18,848 | 19,072 | 0 |
| Z, specialized Gate | 18,848 | 19,072 | 0 |

All 30 fresh intervals in the [record](layout.jsonl) added 2,441,216
bytes in exactly 128 allocations. All 30 controls recorded zero bytes
and zero allocations. Z grew 40 bytes over M and lost the 24-byte
slice header relative to F. The empty objects all had the same heap
cost here. The last column comes from the separate [first-use
comparison](README.md) and [Z check](static/result.json). The 128 KiB
saving is relative to F. M has no shadow page.

These observations apply to the Go 1.27.1 darwin/arm64 builds. Empty
objects omit the later costs of binding callbacks, cache allocation,
tensor storage and layer execution. A stack allocation, embedded
struct or different allocator may have a different cost. This does
not measure process RSS or throughput.

## Reproduce

Run from the repository root with the pinned revisions available
and the Go dependency in the local module cache. The test only needs
the compiled package. For each arm, compare the two file hashes and
the `LAYOUT` payload with the corresponding line in the record.
A change in a process-wide allocation counter must be reported
separately before attributing it to the workspace.

~~~sh
set -eu
D=validation/performance/m4-llama-gate-reuse/order/residency/attention/row
OUT=$(mktemp -d)
export GOMAXPROCS=1 CGO_ENABLED=0 HF_HUB_OFFLINE=1 GOPROXY=off
go version
git archive --format=tar -o "$OUT/main.tar" 8d8f0c73c9d7f6b7251e8a9d2bb642a24c1a3f04 -- go.mod go.sum cmd/monolith
for arm in M F R B D Z; do
    T="$OUT/$arm"
    mkdir "$T"
    tar -xf "$OUT/main.tar" -C "$T"
    case "$arm" in
        M) ;;
        Z) python3 -B -S "$D/specialize.py" > "$T/row.patch" ;;
        *) python3 -B -S "$D/export.py" "$arm" > "$T/row.patch" ;;
    esac
    if [ "$arm" != M ]; then
        git -C "$T" apply row.patch
    fi
    cp "$D/workspace_class.go.txt" "$T/cmd/monolith/workspace_class_test.go"
    shasum -a 256 "$T/cmd/monolith/monolith.go" "$T/cmd/monolith/workspace_class_test.go"
    (cd "$T" && go test -buildvcs=false -count=1 -v -run '^TestWorkspaceClass$' ./cmd/monolith)
done
~~~
