# Ordinary Llama command line on M4

**The cold timing comparison has no valid pairs.** System swap-outs stopped the first pair and the stricter restart timed out before launch. The fixed-KV decode estimate cannot be used to predict whole-request latency.

The [protocol](protocol.md) fixes the same input and build settings for the original main package (M) and the [attention handoff](../README.md) (F). Both ordinary binaries contain the exact same respective runtime sources as the earlier fixed-KV comparison. The Go test harness, weight mapping, trace hooks and scheduling switches are absent. A rebuild reproduced both executables and the entire 1,024-token prompt byte for byte.

## Comparison

The [first attempt](interrupted/journal.jsonl) produced 64 tokens in M in 225.661 seconds. System swap-outs rose by 1,780 during F and the controller stopped it without a completion. This pair contributes no elapsed ratio. The [restart](restart.md) requires an additional 60 seconds with at least 50% free memory before each launch.

There were 120 [recovery readings](expired/journal.jsonl) over ten minutes. Available memory ranged from 47% to 50%. The final 11 readings all reached 50%, covering about 50 seconds. There was no qualifying launch window. The [score](result.json) records an empty pair list and the two stops. No earlier sample was carried forward for timing.

A separate [correctness check](parity.md) started F after a qualifying [60-second window](parity/settle.jsonl). System swap-outs rose from 71,556 to 85,512 with 34% free memory. The [last observation](parity/journal.jsonl) was 18.07 seconds after the pre-launch check. The controller terminated its process before any response. The [result](parity/result.json) has no candidate signature. Exact 64-token CLI agreement on this trained model remains unverified. These system counters cannot attribute the pressure to a process.

The candidate applied to a temporary main checkout rebuilt the exact F CLI binary, verified by SHA-256. That checkout passed the Go race suite, vet, CLI smoke and focused Q4 checks under pure Go and each of the three NEON settings on this M4. A separate [synthetic generation test](../functional/README.md) exercises the runtime without the pretrained weights.

The timer starts just before process creation and ends when the owner observes exit. It covers loading, quantization, tokenization, all prompt work, generation and shutdown. The controller polls for exit every 10 ms and samples host state about every two seconds. CPU is the child's user plus system time from wait4. Peak RSS uses Darwin bytes divided by 2^30. The operating system can retain file cache across launches. A fresh process does not imply cold disk caches.

A 64-token completion has 63 single-token forwards after the prompt. The first token is sampled from the final prompt logits. The new path applies only to the eligible decode steps. The full clock cannot identify their separate speed or the input cost. This is one greedy output check and offers no broader text-quality estimate.

## Reproduce

From the checkout root, recompute the [result](result.json) using only the archived metadata. Output text and token IDs stay outside the repository. The archive retains hashes of the complete JSON bytes, UTF-8 completion text and token list. These verify agreement between recorded signatures. A new generation is needed to reproduce the actual output. The original CLI pair is pinned to [the pre-restart collector](https://github.com/RyoSpiralArchitect/sr_go_transformer/tree/6c197a3/validation/performance/m4-llama-gate-reuse/order/residency/attention/confirm/cli).

~~~sh
set -eo pipefail
D=validation/performance/m4-llama-gate-reuse
C="$D/order/residency/attention/confirm/cli"
python3 -B -S "$C/replay.py" | cmp - "$C/result.json"
python3 -B -S "$C/parity.py" | cmp - "$C/parity/result.json"
~~~

To build both CLIs and repeat the check, use a full checkout with the pinned revisions available on an M4 with Go 1.27.1. Set LLAMA_SNAPSHOT to the pinned local Llama 3.2 3B model directory. Use a private, empty directory. Keep the two batches sequential. If the controller stops, preserve the full directory.

~~~sh
OUT=$(mktemp -d)
python3 -B -S "$C/prepare.py" "$OUT" "$LLAMA_SNAPSHOT"
cmp "$OUT/config.json" "$C/config.json"
for batch in 1 2; do
  mkdir "$OUT/$batch"
  python3 -B -S "$D/order/channels/settle.py" "$OUT/$batch"
  python3 -B -S "$C/generate.py" "$OUT" "$LLAMA_SNAPSHOT" "$batch"
done
python3 -B -S "$C/replay.py" "$OUT"
~~~

See [the exact build and inference options](config.json). The command below uses the new executable alone. Use M in its place for the pinned main.

~~~sh
"$OUT/F" infer local -dir "$LLAMA_SNAPSHOT" -context 1152 \
  -weight-format q4-mixed -weight-mib 8192 generate \
  -kv-format f16 -kv-mib 1024 -threads 4 -temperature 0 \
  -repeat-penalty 1 -seed 1 -max-tokens 64 -json -prompt-file "$OUT/prompt.txt"
~~~

For a separate correctness check, prepare a fresh OUT as above. Set MAIN_JSON to the file containing the complete unedited JSON response from M on this exact prompt. The controller checks that file against the original digest before starting F. Only run the verifier with a new directory if generation succeeds. A stopped check is never a successful match.

~~~sh
python3 -B -S "$C/parity.py" "$OUT" "$LLAMA_SNAPSHOT" "$MAIN_JSON"
python3 -B -S "$C/parity.py" "$OUT/parity"
~~~
