# Q4 worker scheduling on Apple M4

Each parallel projection in the reference submits four disjoint output ranges and receives four completions. The candidate computes the fourth range on the calling goroutine when automatic Darwin arm64 Q4 is active, the projection has one input row, exactly four workers are configured, and `input columns × outputs ≥ 1,048,576`. It sends three ranges and joins all three before reusing the borrowed descriptor. This experiment keeps the kernel, tile boundaries, model data and workspace sizes identical. One-worker, explicit-mode and two-row paths retain their scheduling policy.

## Decision

The release keeps its four-worker scheduling policy. In the primary Llama 3.2 3B single-session case the candidate took 1.75% longer in the median paired comparison and lost all eight rounds. The wave ratios were 1.0269 and 1.0091. The median absolute within-binary repeat deviations were 1.27% for the reference and 2.17% for the candidate. All five regression controls passed.

| Model | Sessions | Reference tok/s | Owner computes tok/s | Paired time B/A | Faster rounds | Fully separated rounds | Criterion |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Llama 3.2 3B | 1 | 12.53 | 12.27 | 1.0175 | 0/8 | 0/8 | Missed target |
| Llama 3.2 3B | 2 | 14.80 | 14.82 | 0.9991 | 4/8 | 2/8 | Passed |
| Qwen2.5 0.5B Instruct | 1 | 54.77 | 54.70 | 1.0103 | 2/8 | 0/8 | Passed |
| Qwen2.5 0.5B Instruct | 2 | 83.15 | 82.89 | 0.9997 | 4/8 | 2/8 | Passed |
| GPT-2 | 1 | 159.00 | 155.93 | 1.0199 | 0/8 | 0/8 | Passed |
| GPT-2 | 2 | 250.17 | 250.69 | 0.9943 | 6/8 | 1/8 | Passed |

Throughput is the median aggregate output tokens per second. The paired ratio uses the seven timed forward calls per replay. Prefix preparation, logits hashing, greedy selection and HTTP handling are outside the forward timer. Two sessions emit two tokens per forward. Both arms allocated a median of 14 objects and 29,568 bytes per seven-step replay in all six cases. The minimum journaled free memory in the ordinary runs was 76% on Llama and 86% on Qwen and GPT-2. Swapouts stayed constant. Additional readings before each worker process starts enforce the same memory limits. [Paired results](results.json) · [Frozen criteria](protocol.json)

## What changed in the scheduler

Before the host restart, a separate instrumented Go build traced one seven-step replay after warmup for each arm and session count on Llama 3.2 3B. Job counts are actual sends and receipts. Wake counts are `Waiting → Runnable` goroutine transitions caused by those channel sends, attributed using the sending stack, owner ID and receiving goroutine ID. The trace spans restoration and signature hashing. Its durations are excluded from qualification.

| Sessions | Arm | Parallel dispatches | Jobs sent / acknowledged | Worker wakes | Owner wakes |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Reference | 1,575 | 6,300 / 6,300 | 6,300 | 6,070 |
| 1 | Candidate | 1,575 | 4,928 / 4,928 | 4,928 | 4,056 |
| 2 | Reference | 1,575 | 6,300 / 6,300 | 6,300 | 6,121 |
| 2 | Candidate | 1,575 | 6,300 / 6,300 | 6,300 | 6,066 |

Each of Q/K/V/O, Gate, Up and Down ran 196 times. Attention also ran 196 times and the vocabulary head ran seven times. The K/V projections split 32 tiles among workers, Q/O/Down split 96 and Gate/Up split 256. At one session the candidate removes 1,372 worker submissions and 2,014 observed owner wakes. The number of joins is identical. Operating-system wakeups and time lost specifically to scheduling require separate evidence. [Full trace counts and compact raw Go traces](traces/) · [Trace signatures](diagnostic.jsonl)

## Design and evidence

Two ordinary resident executables compare commits `21190ef` and `6880d9e` at four workers with Q4-mixed weights, FP16 KV and a 128-token prefix. The reference executable is byte-identical to the preceding release's accepted binary. Two waves reverse process startup and session order. Each of eight rounds balances two reference and two candidate samples, with two complete replays per sample. The archive retains all 64 replays per model/session case. Replays check all FP32 logits, live FP16 KV, greedy IDs, cache positions, allocated KV and workspace capacity against the preceding release. [Source and executable hashes](builds.json) · [Llama](llama32-3b.jsonl) · [Qwen](qwen25.jsonl) · [GPT-2](gpt2.jsonl)

Llama single-session had to improve by at least 3% in paired time, win at least seven rounds, separate both candidate samples from both controls in six rounds, beat both within-binary repeat deviations, and improve in both waves. Each of the five controls had a 5% paired-median and 8% per-wave regression limit. Median allocation counts had to match. All sampled host readings including startup required at least 30% free memory and no new swapouts during the run. RSS is a resident-process reading before exit in each wave.

Before collecting the completed journals, an initial Llama run reached both handshakes and encountered `ENOSPC` writing the first warmup. A second attempt stopped during model loading after the host swapout counter increased by 1,812 pages. Neither contains a timed sample. A host restart discarded the temporary RAM working directory. The post-restart collection rebuilt and verified all four binary hashes, used fresh processes for all three models and retained the original thresholds and schedule. Only the completed journals enter scoring. [Initial journal](first-llama-incomplete.jsonl) · [Memory stop](llama-memory-stop.jsonl) · [Write error and post-restart preflight](host-recovery.json)

The ordinary `infer-hf` CLI uses the direct fallback path. It reproduced four successive full-vocabulary logit vectors and greedy IDs from the released CLI on all three models at Q4-mixed and on GPT-2 at full Q4. The resident comparisons exercise the fixed four-worker pool. Only the separate Llama observer includes Go trace instrumentation. [CLI evidence](cli.json)

## Shared completion follow-up

The second candidate sends the same four partitions as the release. The
executor owns a reusable `sync.WaitGroup`. It calls `Add(4)` before publishing
the first job and each worker calls `Done` after its output and borrowed references
are finished. The owner waits once for the group. This changes the join for all
parallel projections in the four-worker benchmark. The executor struct grows
from 120 to 128 bytes and drops its buffered completion channel. The two arms
use the same resident fixture, Go compiler, native kernels and model snapshot.
[Build manifest](barrier/builds.json) · [Frozen screening order](barrier/protocol.json)

| Model | Sessions | Reference tok/s | Shared completion tok/s | Paired time B/A | Faster rounds | Fully separated rounds | Criterion |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Llama 3.2 3B | 1 | 12.11 | 12.14 | 1.0113 | 3/8 | 0/8 | Missed target |
| Llama 3.2 3B | 2 | 15.02 | 15.06 | 1.0032 | 3/8 | 3/8 | Passed |

The single-session candidate won three of eight rounds, with wave time ratios of 1.0257 and 0.9978. The per-arm throughput medians use independent order statistics. The decision compares elapsed times within each paired round, giving a 1.0113 median ratio. Both arms again recorded 14 allocations and 29,568 bytes per seven steps at both session counts. The lowest journaled free memory was 85% and swapouts stayed constant.

The shared completion missed the Llama criterion. The prespecified stop ended collection after both Llama session counts. Qwen and GPT-2 were conditional controls. The release keeps its completion channel.

[Paired results](barrier/results.json) · [Llama 3.2 3B journal](barrier/llama32-3b.jsonl)

## Reproduce

Use a Git checkout containing the pinned revisions, an Apple M4, Go 1.27.1 for darwin/arm64, Python 3.10+ and the three local snapshots whose file hashes appear in the journals. Staging symlinks the source files and verifies their bytes. Use fresh output directories.

```sh
v=validation/performance/m4-worker-wake-20261202
prev=validation/performance/m4-q4-dot-20261202
out=$(mktemp -d)
python3 -B -S "$prev/study.py" build "$out/previous"
python3 -B -S "$v/trial.py" build "$out/previous/B" "$out/builds"
python3 -B -S "$v/trial.py" run llama32-3b "$LLAMA_SNAPSHOT" "$out/builds" "$out/diag" --trace
python3 -B -S "$v/trial.py" run llama32-3b "$LLAMA_SNAPSHOT" "$out/builds" "$out/llama32-3b"
python3 -B -S "$v/trial.py" run qwen25 "$QWEN_SNAPSHOT" "$out/builds" "$out/qwen25"
python3 -B -S "$v/trial.py" run gpt2 "$GPT2_SNAPSHOT" "$out/builds" "$out/gpt2"
for model in llama32-3b qwen25 gpt2; do
  cp "$out/$model/events.jsonl" "$out/$model.jsonl"
done
cp "$out/diag/events.jsonl" "$out/diagnostic.jsonl"
python3 -B -S "$v/score.py" --directory "$out"
python3 -B -S "$v/trace_report.py" export "$out/diag" "$out/traces"
python3 -B -S "$v/cli_logits.py" "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/cli"
python3 -B -S "$v/barrier.py" build "$out/builds/A" "$out/barrier-builds"
python3 -B -S "$v/barrier.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/barrier-builds" "$out/barrier"
python3 -B -S "$v/barrier.py" score --directory "$out/barrier"
```

The checked-in time and numerical results can also be replayed on Linux without weights or a Go installation. Recounting the raw execution traces uses Go 1.27.1 and no model files.

```sh
python3 -B -S -m unittest discover -s "$v"
python3 -B -S "$v/trace_report.py" verify "$v/traces"
```
