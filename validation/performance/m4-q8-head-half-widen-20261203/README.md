# Widening a single-row Q8 output head through FP16 on Apple M4

Widening signed Q8 weights through FP16 reduced the four-output kernel's paired median projection time by 2.26% on Llama 3.2 3B. The new kernel won six of 12 pairs. Its median time was lower in one measurement order and higher in the other. The projection screen retained the released two-output kernel. Whole-decoder timing stopped at this decision. [Screen results](screen-results.json) · [Decision](decision.json)

## What ran

On Go 1.27.1 for darwin/arm64, four workers ran single-session inference with Q4-mixed weights, a 128-token prefix and an FP16 KV cache. Two fresh processes each captured seven 3,072-element activations at the tied output head. Each kernel used the same resident Q8 matrix and block scales to project those activations onto all 128,256 vocabulary logits. Model loading, decoder forwards, output hashing and routing witnesses ran outside the timed sweeps. [Protocol](protocol.json) · [Input and logit reference](../m4-q8-head-single-20261202/reference.json)

| Arm | Computation on one activation | Witnessed native calls per projection |
| --- | --- | ---: |
| A | Released two-output kernel | 64,128 |
| C | Previous dedicated four-output kernel | 32,064 |
| D | Four-output kernel with FP16 widening | 32,064 |

D sign-extends bytes to 16-bit integers, converts eight at a time to FP16, then widens each half of the vector to FP32. Every signed byte is exactly representable in both floating-point formats. C and D use the same input order, FP32 accumulation and 64-weight block scales. D checks the Darwin arm64 FP16 feature before selecting its specialized leaf. The untimed witnesses counted the requested leaf in both processes and verified its complete output. [Source revisions](protocol.json) · [Instrumented build](screen-build.json)

## Projection timings

For each contrast, the two resident processes each ran three pairs in each order. A sweep covers all seven activations. The table shows the candidate/reference time ratio within each pair, with medians pooled and split by order. [Raw events](screen.jsonl) · [All process, order and allocation results](screen-results.json)

| Candidate / reference | Median time ratio | Candidate faster | Reference first | Candidate first |
| --- | ---: | ---: | ---: | ---: |
| C / A | 0.5644 | 12/12 | 0.6010 | 0.5599 |
| D / A | 0.5705 | 12/12 | 0.5921 | 0.5698 |
| D / C | 0.9774 | 6/12 | 1.0448 | 0.9464 |

D took 42.95% less median paired time than A. Against C, its median reduction was smaller than the 3.46% pooled median absolute variation from repeated sweeps of the same kernel. With C first, D took 4.48% longer. With D first, D took 5.36% less time. The first sweep always wrote to destination buffer 0 and the second to buffer 1. Each kernel used both slots equally often, but the measurements cannot distinguish a timing-order effect from a buffer effect. The D/C comparison missed the nine-win requirement, the requirement for improvement in both orders and the requirement to exceed same-kernel variation.

All 672 measured projections reproduced the reference logits bit for bit. Every arm recorded a median of seven allocations and 896 allocated bytes per seven-projection sweep in each applicable comparison. The lowest sampled free-memory percentage was 75%, with zero new swapouts. The protocol required D to pass against both A and C before collecting decoder timings. [Archived selection](decision.json)

## Reproduce

From the repository root, replay the archived result on any host with Python 3.10 or later. When a PR or push adds this decision to its base, CI checks the production files in the resulting integration tree. On a PR it checks the test merge commit. On a push to main it checks the pushed tip. To reproduce the release check after merge, set `PUBLICATION_REV` to the merge commit shown on [PR #105](https://github.com/RyoSpiralArchitect/sr_go_transformer/pull/105).

~~~sh
v=validation/performance/m4-q8-head-half-widen-20261203
python3 -B -S "$v/screen.py" score "$v/screen.jsonl"
python3 -B -S "$v/ordinary_gate.py" decision "$v/ordinary" --screen "$v/screen.jsonl"
python3 -B -S -m unittest discover -s "$v"
python3 -B -S "$v/release.py" "${PUBLICATION_REV:?Set PUBLICATION_REV to the integration commit}"
~~~

For a fresh collection, use a full Git checkout containing the three protocol revisions, Go 1.27.1 and an Apple M4 with FEAT_FP16. Set `LLAMA_SNAPSHOT` to the local Llama snapshot with the file digests in the first event. The conditional whole-decoder comparison also needs the pinned Qwen2.5 0.5B and GPT-2 snapshots. Build identities must match the published manifests. [Instrumented manifest](screen-build.json) · [Ordinary manifest](builds.json)

~~~sh
set -eu
v=validation/performance/m4-q8-head-half-widen-20261203
out=$(mktemp -d)
python3 -B -S validation/performance/m4-q4-dot-20261202/study.py build "$out/fixture"
fixture="$out/fixture/B"
python3 -B -S "$v/screen.py" build "$fixture" "$out/capture"
python3 -B -S "$v/ordinary_gate.py" build "$fixture" "$out/arms"
cmp "$v/screen-build.json" "$out/capture/build.json"
cmp "$v/builds.json" "$out/arms/builds.json"
python3 -B -S "$v/screen.py" run "$LLAMA_SNAPSHOT" "$out/capture" "$out/screen"
events="$out/screen/events.jsonl"
python3 -B -S "$v/screen.py" score "$events" > "$out/result.json"
if python3 -B -S -c 'import json,sys; sys.exit(not json.load(open(sys.argv[1]))["passed"])' "$out/result.json"; then
  python3 -B -S "$v/ordinary_gate.py" run "$LLAMA_SNAPSHOT" "$QWEN_SNAPSHOT" "$GPT2_SNAPSHOT" "$out/arms" "$out/ordinary" --screen "$events"
fi
python3 -B -S "$v/ordinary_gate.py" decision "$out/ordinary" --screen "$events"
~~~
