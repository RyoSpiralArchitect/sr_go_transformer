# Replaying the M4 wakeup studies

The committed [worker study](README.md) and [attention study](attention/README.md) have separate timing journals. Each also has a scheduler trace projection. The estimates use the untraced observations only. These commands start at the repository root and need Python 3, with no model or Go installation.

~~~sh
set -eo pipefail
D=validation/performance/m4-llama-gate-reuse
R="$D/order/residency"
python3 -B -S "$R/score.py" | cmp - "$R/result.json"
python3 -B -S "$R/attention/report.py" | cmp - "$R/attention/result.json"
python3 -B -S -m unittest discover -s "$D"
~~~

The scores include hashes of their input files. A fresh private run uses an uncompressed journal, so its journal hash covers the plain file. The published journal hash covers the gzip archive.

## Collecting new data

Use Apple M4 with Go 1.27.1, the [pinned local weights](../../../m4-key-scores/llama/result.json), a full checkout containing both revisions in the [original experiment](../../README.md), AC power and normal power mode. Set LLAMA_SNAPSHOT to the model directory. Use an empty, private directory outside the checkout. The fixed prefix files can be reused after verification. The two studies have distinct binaries named T. Run studies and traces one at a time. Stop if a guard fails and retain the whole directory.

~~~sh
set -eo pipefail
D=validation/performance/m4-llama-gate-reuse
R="$D/order/residency"
X="$R/attention"
OUT=$(mktemp -d)
P="$OUT/worker"
H="$OUT/attention"
mkdir "$P" "$H" "$P/trace" "$H/trace"
python3 -B -S "$D/resident.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/verify_snapshot.py" "$OUT"
python3 -B -S "$R/build.py" "$P"
python3 -B -S "$X/stage.py" "$H"
for dir in "$P" "$H"; do
  ln -s "$OUT/snapshots" "$dir/snapshots"
  ln -s "$OUT/snapshots" "$dir/trace/snapshots"
  ln -s "$dir/T" "$dir/trace/T"
done
for mode in G T; do cmp "$P/$mode.json" "$R/$mode.json"; done
cmp "$H/T.json" "$X/T.json"
~~~

The [two-load design](paired-loads.md) supersedes the initial four-process schedule. Use the higher preflight threshold before this panel. Every new trace and both attention passes use the original preflight as specified.

~~~sh
python3 -B -S "$R/restart.py" "$P"
python3 -B -S "$R/paired_loads.py" "$P" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/order/channels/settle.py" "$P/trace"
python3 -B -S "$R/runtime.py" observe "$P/trace" "$LLAMA_SNAPSHOT"
python3 -B -S "$R/runtime.py" extract "$P/trace" | gzip -n -9 > "$P/trace/wakeups.jsonl.gz"
python3 -B -S "$R/score.py" "$P" > "$P/result.json"

python3 -B -S "$D/order/channels/settle.py" "$H"
python3 -B -S "$X/panel.py" run "$H" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/order/channels/settle.py" "$H/trace"
python3 -B -S "$X/panel.py" observe "$H/trace" "$LLAMA_SNAPSHOT"
python3 -B -S "$X/panel.py" extract "$H/trace" | gzip -n -9 > "$H/trace/wakeups.jsonl.gz"
python3 -B -S "$X/report.py" "$H" > "$H/result.json"
~~~

## What a trace record means

Each row in `trace/wakeups.jsonl.gz` describes four worker goroutines in one seven-forward replay. Slots are creation order within a fresh cohort. The first quartet warms up. For every worker that blocked receiving a job, the reducer matches a transition to runnable from the executor owner's send and then the first transition to running. Closing the queue can also wake a waiting worker. Count these separately in `closed` and exclude them from `events`. The loader's cohort is excluded. No worker clock determines eligibility.

Each event stores `[slot, phase, ready_to_running_ns, same_P, activation_ns]`. Phase identifies the grouped Gate/Up call, combined QKV call (including F's attention), or another send by stack. The last two fields indicate whether the receiver resumed on the issuer's Go P and the time from the send making it runnable to the last idle-to-running transition of the receiving Go P before execution. The sentinel −1 means no such transition in that interval. P identifies a Go scheduler resource. It cannot identify a physical core, duration of sleep, energy or the critical path. Buffered jobs and successful polls can run without a receiver wakeup.

Keep model files, exported tensors, binaries, raw execution traces and process logs private. The committed projections allow recalculating the statistics. Re-extracting scheduler transitions from a particular raw trace requires the original private file.
