# Qwen eight-token HTTP streaming on Apple M4

This study uses Qwen2.5-0.5B-Instruct, Q4-mixed weights, FP16 KV and four fixed workers. It uses both ordinary server executables from #109. Their complete build manifests and executable hashes match the earlier comparison. It keeps the same greedy prompts, seeds, server flags and local transport. Each request asks for eight tokens. [Earlier HTTP and fixed-KV measurements](../m4-qwen-decode-control-20261204/README.md) · [Fresh-resident controls](../m4-qwen-decode-factorial-20261204/README.md)

## Design

Two simultaneous localhost clients use different 4,096-token prompts and record the monotonic timestamp of each complete token event. The servers start fresh in each of four waves. Across the waves, A and B exchange launch order and timed order independently. Warmups always run A then B. Only one executable serves a timed group at a time.

TTFT runs from the start of POST through the first complete token event. The first-to-eighth interval sums the next seven token gaps. The fourth minus the first arrival measures the combined gap for tokens 2–4. Each metric reports both the mean of the clients and the slower client in a group. The timing unit is one matched group, so two client streams do not count as two independent pairs. Per-token timings and total time to token 8 are descriptive.

At 4,096 tokens, both TTFT metrics must improve by at least 2% on the paired medians. Each must also win at least three of four pairs for two sessions and both pairs for one session. First-to-eighth latency can increase by at most 5%. The 128- and 1,024-token single-session controls allow a maximum of 5% on both timings. We verify SSE token IDs and text and the complete terminal JSON for every run. Only a passing two-session stage triggers the single-session controls. [Protocol](protocol.json)

## Results

The current implementation remains selected. The 4,096-token candidate passed with both one and two clients. The first-to-eighth-token interval at 1,024 tokens with one client increased by 10.24% against the 5% limit. The corresponding paired ratios were 1.1517 and 1.0531. This control determines the release decision. [Release decision](decision.json)

| Prompt × sessions | TTFT mean | TTFT slowest | First to eighth mean | First to eighth slowest | Tokens 2–4 slowest | POST to eighth slowest | Gate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 4096x2 | 0.7719 | 0.7707 | 0.8657 | 0.9699 | 0.9504 | 0.7711 | pass |
| 128x1 | 1.0043 | 1.0043 | 0.9658 | 0.9658 | 0.9538 | 1.0022 | pass |
| 1024x1 | 1.0386 | 1.0386 | 1.1024 | 1.1024 | 1.0673 | 1.0389 | hold |
| 4096x1 | 0.7493 | 0.7493 | 0.9657 | 0.9657 | 0.9656 | 0.7496 | pass |

The table reports medians of paired B/A duration ratios. Lower is faster. A denotes the current release before this study. B denotes the grouped prefill candidate.

Across the two-client waves, the slowest client per group reached the first token at medians of 323.08 s for A and 249.11 s for B. It reached token 8 at 323.32 s for A and 249.36 s for B. These individual medians can differ from the paired percentage estimates. [Two-client result](long/result.json) · [Raw streams](long/http.jsonl)

The two-client groups used 135, 143 engine ticks. First-event arrival skew differed between the observed schedules (135 ticks, 0.53–0.57 ms, 143 ticks, 1333.95–1871.78 ms). Mean first-to-eighth ratios ranged from 0.5583 to 1.2745. SSE intervals reflect engine scheduling and delivery as well as compute. The earlier fixed-KV finding refers to model calls from prepared inputs, and its cause remains unresolved.

The single-session checks reused the same output policy. The full eight-token sequence and terminal JSON matched for each input across both phases wherever the same input was used. [Single-session results](controls/result.json) · [Raw streams](controls/http.jsonl)

Minimum sampled free memory was 73%. Swapout counts did not increase.

## Replay

From the repository root on Python 3.10 or newer, replay the archived measurements and check the production source at the publication revision.

~~~sh
D=validation/performance/m4-qwen-http8-20261204
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
~~~

For a fresh run use the pinned M4 Go toolchain and the same model snapshot. Build both ordinary binaries into a new directory using #109's collector. The new collector checks their exact manifests and binaries against the previous study. Keep each phase in its own new output directory.

~~~sh
PREVIOUS=validation/performance/m4-qwen-decode-control-20261204
python3 -B -S "$PREVIOUS/long_http.py" build A "$BUILDS"
python3 -B -S "$PREVIOUS/long_http.py" build B "$BUILDS"
python3 -B -S "$D/stream8.py" long "$QWEN_SNAPSHOT" "$BUILDS" "$LONG_RUN"
python3 -B -S "$D/replay.py" "$LONG_RUN" long
~~~

If the long stage passes, run the single-session controls with the same inputs and binaries.

~~~sh
python3 -B -S "$D/stream8.py" controls "$QWEN_SNAPSHOT" "$BUILDS" "$CONTROL_RUN"
python3 -B -S "$D/replay.py" "$CONTROL_RUN" controls
~~~
