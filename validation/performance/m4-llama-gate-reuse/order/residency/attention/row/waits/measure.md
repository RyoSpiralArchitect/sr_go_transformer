# Collecting new M4 observations

[Summary](README.md) · [Offline tests and standalone export](README.md#reproduce)

Use full paths for the run, model, reference and snapshot
directories. Run these commands from the repository root.

```sh
p=validation/performance/m4-llama-gate-reuse
r=$p/order/residency/attention/row
j=$r/waits
```

Use a private empty directory with the original
[snapshots](../../../../../resident.py), the same local checkpoint
and the exact Darwin arm64 Go version in the manifests. Keep
`HF_HUB_OFFLINE=1` and `GOMAXPROCS=4`. The scripts check checkpoint
files and the three original parent digests. The resident harness stages the full package
from `509c08c4`, including the earlier grouped projections. The standalone
export applies those changes and the candidate to `8d8f0c73`.
The resulting runtime source must match the one in the resident
manifest. All other production Go and assembly sources agree between
those revisions. The T, J and Y test executables are separate from production builds.

```sh
# Set run to an empty private directory, snapshots to the verified
# parent directory and model to the pinned checkpoint directory.
export GOMAXPROCS=4 HF_HUB_OFFLINE=1
mkdir "$run/build"
python3 -B -S "$j/stage.py" "$run/build" G T U J X Y
for key in G R T H U V J X Y K
do
  d="$run/$key"
  mkdir "$d"
  ln -s "$snapshots" "$d/snapshots"
  case "$key" in
    R|H) exe=T ;;
    V) exe=J ;;
    K) exe=Y ;;
    *) exe="$key" ;;
  esac
  ln -s "$run/build/$exe" "$d/$exe"
  ln -s "$run/build/$exe.json" "$d/$exe.json"
  if [ "$key" = V ] || [ "$key" = K ]; then ln -s "$d/$exe" "$d/T"; fi
  case "$key" in
    J) python3 -B -S "$j/headroom.py" "$d" ;;
    X|Y|K) python3 -B -S "$j/headroom.py" "$d" 6 ;;
    *) python3 -B -S "$p/order/residency/restart.py" "$d" ;;
  esac
  python3 -B -S "$j/observe.py" "$d" "$model" "$key"
  case "$key" in
    R|V|K) python3 -B -S "$j/scheduler.py" "$d" 280 ;;
  esac
done
```

For a separate direct comparison using the archived choice, supply
the pinned Z resident executable and manifest in `$previous`.
The original prompt text and completion files are private. Pass the
verified saved main completion as `$reference` for the CLI check.
The score commands use the archived direct and stream results when
checking source and output against the reference study.

```sh
arm=P
d="$run/direct"
mkdir "$d"
ln -s "$snapshots" "$d/snapshots"
ln -s "$previous/Z" "$d/Z"
ln -s "$previous/Z.json" "$d/Z.json"
python3 -B -S "$j/stage.py" "$d" "$arm"
python3 -B -S "$j/headroom.py" "$d"
python3 -B -S "$j/direct.py" "$d" "$arm" "$model"
python3 -B -S "$j/direct.py" "$d" "$arm" > "$run/direct.json"
python3 -B -S "$j/layout.py" "$d" > "$run/layout.json"

mkdir "$run/live"
python3 -B -S "$j/stream.py" "$run/live" build
for n in 1 2 3 4
do
  d="$run/live/$n"
  mkdir "$d"
  case $n in 1|4) a=Z ;; *) a=$arm ;; esac
  ln -s "$run/live/$a" "$d/$a"
  ln -s "$run/live/$a.json" "$d/$a.json"
  python3 -B -S "$j/headroom.py" "$d"
  python3 -B -S "$j/stream.py" "$d" "$n" "$model"
done
python3 -B -S "$j/stream.py" "$run/live" score > "$run/stream.json"
mkdir "$run/command"
python3 -B -S "$j/command.py" build "$run/command"
mkdir "$run/command/cli"
python3 -B -S "$j/headroom.py" "$run/command/cli"
python3 -B -S "$j/command.py" generate "$run/command" "$model" "$reference"

# Stream launches with the same actor
mkdir "$run/L"
python3 -B -S "$j/matched.py" build "$run/L"
python3 -B -S "$j/headroom.py" "$run/L" 6
python3 -B -S "$j/matched.py" run "$run/L" "$model"
python3 -B -S "$j/matched.py" score "$run/L" > "$run/matched.json"

# Independent confirmation of the selected S policy
d="$run/confirm"
mkdir "$d"
ln -s "$snapshots" "$d/snapshots"
ln -s "$previous/Z" "$d/Z"
ln -s "$previous/Z.json" "$d/Z.json"
python3 -B -S "$j/stage.py" "$d" S
python3 -B -S "$j/headroom.py" "$d" 6
python3 -B -S "$j/direct.py" "$d" S "$model"
python3 -B -S "$j/direct.py" "$d" S > "$run/confirmation.json"
python3 -B -S "$j/layout.py" "$d" S > "$run/confirmation-layout.json"
mkdir "$run/command-s"
python3 -B -S "$j/command.py" build "$run/command-s" S
mkdir "$run/command-s/cli"
python3 -B -S "$j/headroom.py" "$run/command-s/cli"
python3 -B -S "$j/command.py" generate "$run/command-s" "$model" "$reference"

# Two fresh pairs with ordinary private models
private_root="$run/private"
mkdir "$private_root"
python3 -B -S "$j/private.py" build "$private_root"
for order in ZS SZ
do
  d="$private_root/$order"
  mkdir "$d"
  ln -s "$snapshots" "$d/snapshots"
  for a in Z S
  do
    ln -s "$private_root/$a" "$d/$a"
    ln -s "$private_root/$a.json" "$d/$a.json"
  done
  python3 -B -S "$j/headroom.py" "$d" 6 60
  python3 -B -S "$j/direct.py" "$d" S "$model" --heap-order "$order"
done
python3 -B -S "$j/private.py" score "$private_root" > "$run/private.json"

# Set z_cli to the earlier Z command from ../static/cli.
# This is the actual CLI, distinct from the Z replay executable.
mkdir "$run/sustained"
python3 -B -S "$j/headroom.py" "$run/sustained" 6 60
python3 -B -S "$j/service.py" "$run/sustained" "$model" "$z_cli" "$run/command-s/S"
python3 -B -S "$j/service.py" "$run/sustained" > "$run/sse.json"
```

Each live run uses a fresh directory. [reference.py](reference.py)
runs the two earlier binary traces separately, with the original
binary symlinked to T. Pass 56 to the trace extractor for each.
[archive.py](archive.py) retains every replay, representing worker
timestamps by phase sums per step and scheduler intervals by ordered
events. The original trace files, per-job clock logs, executables,
prompts, weights and generated text stay private. The archived
per-step paths use the column order in `archive.COLUMNS`.
[report.py](report.py) rechecks schedule, clocks, guards, hashes,
parent checks and signatures before scoring. For a new reduction of the original
private traces use `python3 -B -S "$j/overlap.py" K "$run/K"`
with their recorded hashes, repeating for R and V. Without raw
traces, `python3 -B -S "$j/overlap.py"` verifies every archived
step against the original per-wake times and recomputes the table.
The main entry point in `report.py` reports the first screen.
The unit tests also recompute the readiness, handoff, activation,
stream, CLI and independent comparisons.

## Compact follow-up

Start with the exact source and workspace checks. Use the same
snapshot, model and reference paths defined above. The two
independent test binaries are for the layout audit only. They
are distinct from the ordinary command and from the two
[one-model](one.md) test binaries.

```sh
python3 -B -S "$j/verify.py" "$run" Z N > "$run/verified-compact.json"
(cd "$run/qa-N" && go test -count=1 ./... && go test -race -count=1 ./...)
python3 -B -S "$j/cold.py" "$run/qa-N" > "$run/callbacks.json"
(cd "$run/qa-N" && python3 -B -S scripts/check_probe_builds.py)
python3 -B -S "$j/stagecheck.py" "$run/qa-N" | cmp - "$j/stagecheck.json"

d="$run/compact"
mkdir "$d"
python3 -B -S "$j/private.py" build "$d" N
python3 -B -S "$j/layout.py" "$d" N > "$run/layout.json"

python3 -B -S "$j/switchcheck.py" > "$run/switch.json"
cmp "$run/switch.json" "$j/switch.json"
```

The [compact plan](compact.md) and its [HTTP count correction](compact-http.md)
describe the abandoned two-copy experiment. See the [admission
checks](admission.md) and [second stop](second-admission/result.json).
Use the one-resident schedule below. Use an empty directory for
each collection. Stop at the first error and retain the journals.
Both ordinary comparisons use the same binary. One reverses every
mixed pair. The trace uses this ordinary binary and the Go test
trace flag. The other diagnostic embeds job clocks and does not
enable Go tracing. Each invocation closes its resident.

```sh
set -e
root="$run/one"
mkdir "$root"
mkdir "$root/bin"
python3 -B -S "$j/shared.py" "$root/bin"
for mode in ZN NZ trace clocks
do
  d="$root/$mode"
  mkdir "$d"
  exe=shared
  if [ "$mode" = clocks ]; then exe=clocks; fi
  ln -s "$root/bin/$exe" "$d/$exe"
  ln -s "$root/bin/$exe.json" "$d/$exe.json"
  ln -s "$snapshots" "$d/snapshots"
  if [ "$mode" = trace ]; then ln -s "$root/bin/shared" "$d/T"; fi
  python3 -B -S "$j/headroom.py" "$d" 6 60
  python3 -B -S "$j/one.py" "$d" "$mode" "$model" > "$d/launch.log"
  python3 -B -S "$j/one.py" "$d" "$mode" > "$d/result.json"
done
python3 -B -S "$j/one.py" "$root" > "$root/result.json"
python3 -B -S "$j/impact.py" "$root" > "$root/impact.json"
python3 -B -S "$j/occupancy.py" "$root" > "$root/occupancy.json"

mkdir "$run/command-n"
python3 -B -S "$j/command.py" build "$run/command-n" N
mkdir "$run/command-n/cli"
python3 -B -S "$j/headroom.py" "$run/command-n/cli" 6 60
python3 -B -S "$j/command.py" generate "$run/command-n" "$model" "$reference"

# Separate 64-token Engine.Stream comparison in one actor
mkdir "$run/long"
python3 -B -S "$j/long_stream.py" build "$run/long"
python3 -B -S "$j/headroom.py" "$run/long" 6 60
python3 -B -S "$j/long_stream.py" run "$run/long" "$model"
python3 -B -S "$j/long_stream.py" score "$run/long" > "$run/long/result.json"
```

The [synthetic switch test](switch.go.txt) also runs without a
checkpoint. Its test-only fixture uses one block repeatedly and
two sparse views of a vocabulary table. Each cell starts with a
fresh workspace. Compare capacities only within that fixture.

Recompute the archived scores on any platform with Python 3.10+
and the standard library from the repository root. No weights, Go
toolchain, network or raw Go trace are needed for this step.

```sh
python3 -B -S "$j/one.py" "$j/one" | cmp - "$j/one/result.json"
python3 -B -S "$j/one.py" "$j/one/trace" trace | cmp - "$j/one/trace/result.json"
python3 -B -S "$j/one.py" "$j/one/clocks" clocks | cmp - "$j/one/clocks/result.json"
python3 -B -S "$j/impact.py" | cmp - "$j/one/impact.json"
python3 -B -S "$j/occupancy.py" | cmp - "$j/one/occupancy.json"
python3 -B -S "$j/command.py" score "$j/cli-n" | cmp - "$j/cli-n/result.json"
python3 -B -S "$j/long_stream.py" score "$j/long" | cmp - "$j/long/result.json"
```
