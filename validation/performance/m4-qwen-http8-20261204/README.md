# Qwen eight-token HTTP streaming on Apple M4

This study uses Qwen2.5-0.5B-Instruct, Q4-mixed weights, FP16 KV and four fixed workers. It uses both ordinary server executables from #109. Their complete build manifests and executable hashes match the earlier comparison. It keeps the same greedy prompts, seeds, server flags and local transport. Each request asks for eight tokens. [Earlier HTTP and fixed-KV measurements](../m4-qwen-decode-control-20261204/README.md) · [Fresh-resident controls](../m4-qwen-decode-factorial-20261204/README.md)

## Design

Two simultaneous localhost clients use different 4,096-token prompts and record the monotonic timestamp of each complete token event. The servers start fresh in each of four waves. Across the waves, A and B exchange launch order and timed order independently. Warmups always run A then B. Only one executable serves a timed group at a time.

TTFT runs from the start of POST through the first complete token event. The first-to-eighth interval sums the next seven token gaps. The fourth minus the first arrival measures the combined gap for tokens 2–4. Each metric reports both the mean of the clients and the slower client in a group. The timing unit is one matched group, so two client streams do not count as two independent pairs. Per-token timings and total time to token 8 are descriptive.

At 4,096 tokens, both TTFT metrics must improve by at least 2% on the paired medians. Each must also win at least three of four pairs for two sessions and both pairs for one session. First-to-eighth latency can increase by at most 5%. The 128- and 1,024-token single-session controls allow a maximum of 5% on both timings. We verify SSE token IDs and text and the complete terminal JSON for every run. Only a passing two-session stage triggers the single-session controls. [Protocol](protocol.json)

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
