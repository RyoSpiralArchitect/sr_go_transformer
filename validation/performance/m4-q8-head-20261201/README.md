# Apple Silicon Q8 vocabulary projection

The comparison runs the previous and candidate binaries at ordinary startup
with four Go workers, Q4-mixed weights, FP16 KV and a 128-token prefix. Each
decode replay times seven single-token forwards from an identical checkpoint.
At two sessions each forward produces two tokens. Loading, prefix preparation,
greedy selection and digesting are outside the forward timer.

## Results

Both row counts met the frozen criteria on all three snapshots. The table
shows median aggregate output tokens per second for each binary. The time
ratio is the median of within-round candidate/reference forward times.
Taking the ratio of the two throughput medians can give a different result.

| Model | Sessions | Previous tok/s | NEON tok/s | Paired time ratio | Faster rounds | Both samples faster |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Llama 3.2 3B | 1 | 3.36 | 3.79 | 0.872 | 8/8 | 8/8 |
| Llama 3.2 3B | 2 | 3.34 | 4.09 | 0.854 | 8/8 | 7/8 |
| Qwen2.5 0.5B Instruct | 1 | 16.90 | 21.83 | 0.736 | 8/8 | 7/8 |
| Qwen2.5 0.5B Instruct | 2 | 21.43 | 29.51 | 0.786 | 8/8 | 6/8 |
| GPT-2 | 1 | 77.64 | 97.13 | 0.813 | 8/8 | 8/8 |
| GPT-2 | 2 | 129.08 | 160.46 | 0.815 | 8/8 | 7/8 |

All 384 timed replays matched on full FP32 logits, FP16 KV, greedy IDs, cache
positions and workspace size. The Llama checkpoints and decode results also
matched the earlier M4 attention study. Within-binary repeat variability was
largest for the Qwen two-session reference, with a median absolute deviation
of 12.8% from a repeat ratio of one. All three models have tied heads. These
are decode measurements on one M4. The timed interval excludes prefill,
sampling, output serialization and server queuing.

The median seven-step allocation count was 14 for both binaries in all six
cases. Median allocated bytes increased from 29,456 to 29,568 per replay,
or 16 bytes per forward. No worker or KV buffers were added. The lowest
sampled host free-memory reading was 46% and no new swapout pages were
observed. The summaries report both processes' RSS just before exit in each
wave. [Llama](llama32-3b.json) · [Qwen](qwen25.json) · [GPT-2](gpt2.json)

In separate Llama CPU profiles, flat samples in the Q8 head functions fell
from 6,970/35,170 to 2,130/22,050 CPU ms at one session (19.8% to 9.7%).
At two sessions they fell from 7,520/43,640 to 2,730/39,010 (17.2% to 7.0%).
Each profile covers four identical replays including hashing. The largest
remaining flat samples are the portable Q4 four-output dot for one session
and the Q4 paired-output dot for two. [Profiles and flat counts](profiles/summary.json)

The ordinary offline CLI also compared every FP32 logit at four successive
greedy positions. The five previous/current comparisons cover Llama Q4-mixed
with both default and `all+attention` Q4 startup, Qwen Q8, GPT-2 Q8 and the
GPT-2 FP32 fallback. [CLI output IDs, full-vector hashes and binary identities](cli.json)

## Decision rule

Assess one and two input rows independently across Llama 3.2 3B, Qwen2.5 0.5B
and GPT-2. A row count qualifies for default dispatch when every model passes
the following frozen criteria. The two waves restart both processes, reverse
load and case order, and place the two samples from each binary in balanced
positions. Each sample sums two complete decode replays.

- Both executables must reproduce the full checkpoint and decode signatures
  (logits, KV, greedy IDs, positions and capacity). Record all replays.
- In eight paired rounds, require a median candidate/reference time ratio of
  at most 0.98, at least seven faster rounds and a median below one in both
  waves. In at least six rounds both candidate samples must beat both reference
  samples. Also report the same-binary repeat ratios for each arm.
- Sample the host's free-memory percentage and swapouts through both waves.
  The floor is 30% free memory with zero new swapout pages.

[Protocol](protocol.json)

## Reproduce

Use an Apple M4, Go 1.27.1 for darwin/arm64, Python 3.10 or later and a
checkout containing the commits in the protocol. Point the three snapshot
variables at existing Safetensors directories from the model manifest. The
collector verifies their contents and stages symlinks in a fresh run directory.
Run these commands from the directory containing this README. Execute the
model runs sequentially on an idle machine.

```sh
run=$(mktemp -d)
export GOOS=darwin GOARCH=arm64 GOARM64=v8.0
python3 -B -S measure.py build "$run/builds"
python3 -B -S measure.py run llama32-3b "$LLAMA_SNAPSHOT" "$run/builds" "$run/llama32-3b"
python3 -B -S measure.py run qwen25 "$QWEN_SNAPSHOT" "$run/builds" "$run/qwen25"
python3 -B -S gpt2_context.py "$run/builds" "$run/gpt2-builds"
python3 -B -S measure.py run gpt2 "$GPT2_SNAPSHOT" "$run/gpt2-builds" "$run/gpt2"
for model in llama32-3b qwen25 gpt2; do
    python3 -B -S replay.py "$model" "$run/$model/events.jsonl"
done
python3 -B -S profiles.py "$run/llama32-3b" "$run/builds" "$run/profiles"
python3 -B -S cli.py "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" \
    "$run/cli" --resident-artifacts "$run/builds"
```

The first GPT-2 worker rejected a 2,048-position capacity before warmup or
timing. The replacement fixture requests the snapshot's 1,024 positions for
both binaries. A second startup exposed an assumption in the route counter
that every FFN has a Gate matrix. The final observer skips GPT-2's absent Gate.
Both attempts ended before any timing sample. The measured prefix covers
128 positions and the seven timed
steps end at position 135 in all models.
[Initial journal](gpt2-initial.jsonl) · [Load error](gpt2-initial.txt) ·
[Context-only journal](gpt2-context-only.jsonl) · [Observer diagnostic](gpt2-context-only.txt) ·
[GPT-2 fixture and binary hashes](gpt2-fixture.json)

The archived result can be checked on any platform without models, Go or
network access using `python3 -B -S -m unittest discover -s .`.
The [manifest](manifest.json) records model files, source identities and both
resident executables. The ordinary CLI check also compares the Mach-O
instruction sections built from the timed and reviewed revisions after excluding
only the header verified by `go tool buildid`.
