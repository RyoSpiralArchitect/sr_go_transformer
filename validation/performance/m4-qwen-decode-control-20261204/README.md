# Isolating long Qwen prefill from short-prompt and decode latency

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

The Qwen2.5-0.5B-Instruct study uses one Apple M4, four workers, Q4-mixed weights and FP16 KV. The starting point is the runtime shipped in #108. Historical A and B are the original two builds from that study. The new ordinary comparison uses the current release and candidate C. The streaming journal calls C arm B. [Previous study](../m4-qwen-prefill-20261204/README.md)

The release retains **the existing prefill implementation**. At 4,096 tokens the candidate reduced time to first token by 19.4% for one client and 24.1% for the slower of two clients. After the final prefill tile, its next seven decode calls on two sessions took 5.87% longer in the paired comparison, above the prespecified 5% limit. This was the only performance criterion that failed. All output comparisons passed. The release verifier checks production Go and assembly sources against the selected HTTP build. [Candidate source](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/9498acfc12d16a324aae09cf22f1beaf2fb4bd8f) · [Decision](decision.json) · [Frozen HTTP criteria](http-plan.json)

## The original 1,024-token observation

In #108 the two single-session B/A ratios were 1.2602 and 1.0392. The paired median was 1.1497. Rebuilding the original binaries reproduced their exact hashes. Four new mixed pairs had a median B/A of 0.8971. Timing differences between repeated calls of the same executables were 10.1% for A and 14.7% for B. The ordinary HTTP receipts put queue wait at 0.016–0.044 ms and the time outside joined model compute at 1.92–2.59 ms. In the diagnostic requests both versions ran 344,064 ordinary head tasks and zero grouped seven-head tasks. Layer projections consumed about 22–23 seconds and attention about 5–6 seconds. [Short-request diagnosis](short/README.md)

Both historical forward bodies were also linked into one executable. Each call started from an empty logical cache and used the same model, fixed worker pool, reusable pages and workspace. The paired median of the sum of the 32 forwards was 0.9813 (B slower in 1/4 mixed pairs). The median same-method absolute change was 5.4%. The prespecified test for a repeatable greater-than-5% historical-body penalty returned **false**. The earlier short-prompt slowdown did not recur. The diagnostic locates the variation in model computation within these new requests. The original #108 timings lack per-request stage measurements, so the cause of its 15% result remains unresolved. [Method-body protocol](historical-plan.json) · [Per-tile durations](historical/historical.jsonl)

## Seven decode calls from the same KV

The control wrote the canonical FP16 pages and endpoint logits once per cell. Both residents imported identical bytes and advanced on the same seven fixed greedy inputs. Every replay started from a page fork. One condition measured decode in isolation. The other first ran a 32-token prefill on a separate sibling, then decoded the canonical fork in the same workspace used for the conditioning tile. The gap includes copying the borrowed tile logits for later verification. The benchmark validates all eight logit signatures, generated IDs, positions and live KV against #107. [Protocol](samekv/protocol.json) · [Ordinary receipts](samekv/samekv.jsonl) · [Scored cells](samekv/result.json)

| Prefix | Sessions | Isolated decode C/A | Post-tile decode C/A | Tile C/A | Tile wins | Median tile-to-decode gap (µs) | Gate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1024 | 1 | 1.0393 | 0.9847 | 1.0053 | 4/8 | 13.2 | pass |
| 1024 | 2 | 1.0233 | 0.9397 | 0.9830 | 6/8 | 27.3 | pass |
| 4096 | 1 | 0.9998 | 1.0063 | 0.6615 | 8/8 | 13.4 | pass |
| 4096 | 2 | 1.0011 | 1.0587 | 0.6539 | 8/8 | 26.3 | hold |

Within the same candidate executable and resident, switching which prefill entry ran immediately before the identical seven forwards gave post-tile decode ratios of 0.9953 (one session) and 1.0015 (two sessions) at 4,096. These comparisons reuse the same linked decode code and are descriptive. The between-executable study kept one process per build. For the two-session post-tile cell, the median decode ratio was 1.0156 with A measured first and 1.0748 with C first. The order of the conditioning modes and the executable order were partially correlated. Each ordinary cell uses eight mixed pairs plus same-executable controls. At 4,096 tokens with two sessions, five of the eight post-tile decode ratios exceeded 1.05. The largest step-wise median increases occurred on forwards 2–4. The same-resident comparison did not reproduce this pattern, leaving the source of the between-executable difference unresolved. [All orders, per-step ratios and control variation](samekv/result.json)

## Ordinary streaming HTTP

Each group used one or two actual localhost requests with prefix caching disabled and a one-token output limit. TTFT ends when the first complete token event arrives. The metric for two clients includes both their mean and their slowest request. The second wave restarted the servers and reversed both the arm and input order. The 1,024-token single-session control appears twice per wave. [HTTP receipts](http/http.jsonl) · [HTTP results](http/result.json)

| Prompt tokens | Sessions | Release slowest (s) | C slowest (s) | Slowest C/A | Mean C/A | Slowest wins | Gate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 128 | 1 | 2.27 | 2.28 | 1.0038 | 1.0038 | 1/2 | pass |
| 128 | 2 | 4.77 | 4.79 | 1.0050 | 0.9731 | 1/2 | pass |
| 1024 | 1 | 23.26 | 23.14 | 0.9993 | 0.9993 | 2/4 | pass |
| 1024 | 2 | 46.19 | 46.31 | 1.0025 | 1.0072 | 0/2 | pass |
| 4096 | 1 | 146.16 | 117.80 | 0.8058 | 0.8058 | 2/2 | pass |
| 4096 | 2 | 291.32 | 221.02 | 0.7587 | 0.7600 | 2/2 | pass |

Arm columns are medians across observations. C/A is a median of within-pair ratios. All streamed outputs matched #108. Minimum sampled free memory was 61% for fixed-KV and 65% for HTTP. Both recorded zero new swapouts.

## Reproduction

From the repository root on Python 3.10 or later, replay the archived results and check the source tree at the commit that first published this decision. Use a full Git checkout for source verification.

~~~sh
D=validation/performance/m4-qwen-decode-control-20261204
PUBLICATION_REV=$(git log --diff-filter=A --format=%H -1 -- "$D/decision.json")
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/study_release.py" "$PUBLICATION_REV"
~~~

Fresh timing runs require the pinned M4 toolchain, the specified Qwen snapshot and empty output directories. Build and execute the four stages sequentially to avoid overlap. The recorded small-model probe follows the actual direct-generation and HTTP call sites. [Short HTTP collector](short_collect.py) · [Single-process comparison](historical.py) · [Canonical KV collector](samekv/collect.py) · [Ordinary HTTP collector](long_http.py) · [Caller probe](check_caller_routes.py)

The fixed-KV collector writes the resident manifests to its build directory and the timing journal to its run directory. Use new directories for a live run and assemble the recorded inputs before replay. The commands below assume both residents are built in `$KV_BUILDS` and the model snapshot is in `$QWEN_SNAPSHOT`.

~~~sh
python3 -B -S "$D/samekv/collect.py" run "$QWEN_SNAPSHOT" "$KV_BUILDS" "$KV_RUN"
cp "$KV_BUILDS/A.json" "$KV_BUILDS/C.json" "$KV_RUN/"
python3 -B -S "$D/samekv/replay.py" "$KV_RUN"
~~~

The short study has separate ordinary and diagnostic collectors. [Short-study assembly instructions](short/README.md)
