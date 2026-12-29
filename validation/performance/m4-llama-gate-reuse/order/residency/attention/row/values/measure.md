# Reproducing the three-head experiment

## Read the evidence offline

From the repository root, use Python 3.10+ and its standard library.
The reducers check the schedule and model-output signatures on every
replay, including the readiness and warmup groups.

```sh
set -e
p=validation/performance/m4-llama-gate-reuse
r=$p/order/residency/attention/row
v=$r/values
j=$r/waits
python3 -B -S -m unittest discover -s "$p" -p test_three_head_values.py
python3 -B -S "$v/sweep.py" score "$v" | cmp - "$v/result.json"
python3 -B -S "$v/diagnose.py" quarters "$v" | cmp - "$v/quarters.json"
python3 -B -S "$v/split.py" | cmp - "$v/split.json"
for mode in trace clocks
do
  python3 -B -S "$v/diagnose.py" score "$v/$mode" "$mode" | cmp - "$v/$mode/result.json"
done
python3 -B -S "$j/command.py" score "$v/cli" | cmp - "$v/cli/result.json"
python3 -B -S "$v/streams.py" score "$v/sustained" | cmp - "$v/sustained/result.json"
```

## Generate one ordinary executable

This requires Git, the pinned history and Go. Use a fresh directory
outside your checkout. The exported patch includes the Gate loan,
the two-session grouped projections, the value kernel, their direct
tests and the changes to the older instrumentation scripts. It has
no run-time selector or per-job clocks.

```sh
base=8d8f0c73c9d7f6b7251e8a9d2bb642a24c1a3f04
tmp=$(mktemp -d)
mkdir "$tmp/src"
git archive "$base" | tar -xf - -C "$tmp/src"
python3 -B -S "$v/make.py" sources | cmp - "$v/sources.json"
python3 -B -S "$j/export.py" A > "$tmp/value.patch"
(cd "$tmp/src" &&
 git apply --check ../value.patch && git apply ../value.patch &&
 go test -race -count=1 ./cmd/monolith &&
 CGO_ENABLED=0 go build -trimpath -buildvcs=false -o monolith ./cmd/monolith)
```

## Run on M4

Follow the [same host and snapshot requirements](../waits/measure.md).
Use absolute paths. Set `run` to an empty private directory, `snapshots`
to the three saved parent snapshots' directory, `model` to the local
Llama checkpoint and `reference` to the saved main response. The
first command below builds the test executable and runs its synthetic
switch test. It reuses the previous resident harness and the verified
N source. The build hashes the new kernel files separately.

Keep exactly one resident at a time. Stop on any error and preserve
the entire directory. The programs use exclusive creation for their
journals. They do not download checkpoints.

```sh
export HF_HUB_OFFLINE=1 GOMAXPROCS=4
mkdir "$run/build"
python3 -B -S "$v/make.py" "$run/build" > "$run/switch.json"
for order in forward reverse
do
  d="$run/$order"
  mkdir "$d"
  ln -s "$snapshots" "$d/snapshots"
  ln -s "$run/build/three" "$d/three"
  ln -s "$run/build/three.json" "$d/three.json"
  python3 -B -S "$j/headroom.py" "$d" 6 60
  python3 -B -S "$v/sweep.py" run "$d" "$order" "$model"
done
python3 -B -S "$v/sweep.py" score "$run" > "$run/result.json"

mkdir "$run/command" "$run/command/cli"
python3 -B -S "$j/command.py" build "$run/command" A
python3 -B -S "$j/headroom.py" "$run/command/cli" 6 60
python3 -B -S "$j/command.py" generate "$run/command" "$model" "$reference"
```

The [longer experiment](streams.md) follows the archived eligibility
check in this checkout. Only run it when both orders of your new
fixed-parent comparison also show lower dual medians against both
references. Keep its process independent.

```sh
d="$run/sustained"
mkdir "$d"
python3 -B -S "$v/streams.py" build "$d"
python3 -B -S "$j/headroom.py" "$d" 6 60
python3 -B -S "$v/streams.py" run "$d" "$model"
python3 -B -S "$v/streams.py" score "$d" > "$d/result.json"
```

## Trace and job clocks

The [N/A diagnostics](profile.md) use the ordinary three-way
binary for the Go trace. Only the clocks build inserts job timers.
Both programs measure one process at a time. Preserve raw Go
traces locally. The trace reducer cross-checks two walks before
emitting the compressed event record.

```sh
mkdir "$run/trace" "$run/clocks"
ln -s "$run/build/three" "$run/trace/shared"
ln -s "$run/build/three.json" "$run/trace/shared.json"
ln -s "$run/build/three" "$run/trace/T"
python3 -B -S "$v/diagnose.py" build "$run/clocks"
"$run/clocks/clocks" -test.run='^TestResidentSwitch$' -test.v
for mode in trace clocks
do
  d="$run/$mode"
  ln -s "$snapshots" "$d/snapshots"
  python3 -B -S "$j/headroom.py" "$d" 6 60
  python3 -B -S "$v/diagnose.py" run "$d" "$mode" "$model" > "$d/launch.log"
  python3 -B -S "$v/diagnose.py" score "$d" "$mode" > "$d/result.json"
done
```

## Check the standalone server

Use the exported executable alone. The following example repeats
the functional check using the repository's existing [HTTP
client](../waits/service.py). The archived smoke run used a separate
local client with the same prompts, sampling, warmup and two-client
barrier. It used an ephemeral IPv4 loopback port. This example uses
port 18119. Keep it free of other requests, leave the server on
loopback and stop it with Ctrl+C afterward.

```sh
HF_HUB_OFFLINE=1 GOMAXPROCS=4 "$tmp/src/monolith" infer local \
  -dir "$model" -context 1152 -weight-format q4-mixed -weight-mib 8192 \
  serve -kv-format f16 -kv-mib 1024 -threads 4 -addr 127.0.0.1:18119 \
  -request-timeout 35m -kernel-workers 4 -max-batch 2 -prefill-chunk 64 \
  -token-budget 64 -stream-buffer 16 -queue 4 -prefix-cache-mib 112 \
  -prefix-cache-tail
```

Once the server is ready, run this from another terminal at the
repository root. The first request processes the full prompt.
It can take several minutes. Only the next two requests overlap.

```sh
PYTHONPATH=validation/performance/m4-llama-gate-reuse python3 -B -S - <<'PY'
from concurrent.futures import ThreadPoolExecutor
from order.residency.attention.row.waits import service, stream
from order.panel import require

class Log:
    def save(self, event):
        print(event, flush=True)

a = stream.prompt()
require(a.endswith(" and"), "prompt changed")
prompts = {"A": a, "B": a[:-4] + " sugar"}
seen = {}
with ThreadPoolExecutor(max_workers=2) as pool:
    for kind, order, count in (("prime", "A", 1), ("warm", "AB", 8)):
        result = service.launch(pool, 18119, prompts, order, count, Log())
        service.verify(result, dict(kind=kind, order=order), seen)
        print(kind, result["delta"])
    require(result["delta"]["ticks"] < 16, "no overlap")
PY
```
