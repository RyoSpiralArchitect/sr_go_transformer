# Single-session 1,024-token investigation

Both ordinary binaries reproduce the #108 build hashes. Each resident serves the same eight-word repeated Qwen prompt with prefix caching disabled, four kernel workers, FP16 KV and Q4-mixed weights. A complete request generates one token. Each arm produces the same SSE token ID (16002), text, and terminal response as the historical journal.

## Ordinary binary comparison

The initial #108 ratios were 1.2602 in AB order and 1.0392 in BA order (paired median 1.1497). This predeclared, isolated follow-up collected four mixed pairs and two same-executable pairs in two fresh server waves. All timings include actual localhost streaming delivery. [Frozen protocol](../short-protocol.json) · [Raw journal](ordinary.jsonl)

| Mixed B/A, in collection order | Paired median | AA absolute change | BB absolute change | Historical excess reproduced |
| --- | ---: | ---: | ---: | --- |
| 0.8576, 0.9986, 0.6461, 0.9366 | 0.8971 | 10.12% | 14.66% | false |

Per-request differences of the built-in histogram counts and sums isolate the one request on each idle server. Across the twelve ordinary requests, wall time outside joined model compute ranged from 1.92 to 2.59 ms; queue wait was 0.016–0.044 ms. The seconds-scale swings occurred inside model forwards in these runs. The two original #108 requests per arm did not record per-request stage times. Their exact cause remains unresolved.

## Instrumented ordinary sources

Two mixed pairs (AB, BA) bracket each joined compute stage and count the actual per-head task range and grouped-leaf entries. The last chunk starts at zero-based position 992, with 993 visible positions on its first query row. Both arms executed 344,064 ordinary query-head tasks across 768 attention calls per prompt and zero seven-head grouped calls. The sums below are per-request medians for each arm. [Raw diagnostic journal](diagnostic.jsonl) · [Build provenance](diagnostic-builds.json) · [Complete score](result.json)

| Stage | A (ms) | B (ms) |
| --- | ---: | ---: |
| Joined model compute | 29314.53 | 28237.08 |
| Layer projections | 22804.80 | 21950.40 |
| Attention | 5724.07 | 5512.45 |
| Selected vocabulary projection | 7.23 | 6.93 |
| Other model work | 778.44 | 767.32 |
| Input preparation, including tokenization | 0.87 | 0.83 |
| Queue wait | 0.02 | 0.02 |
| Client TTFT minus server first-token histogram | 0.31 | 0.35 |

Each request traverses 32 chunks. The 5,376 layer projections, 768 attention calls, and one final head projection all join within the model compute histogram window. Timing instrumentation uses separately built servers, so these stage measurements characterize the diagnostic runs. The target model, prompt, worker count, host, and recorded execution orders define the scope.

## Replay

From the repository root, run the commands below with Python 3.10 or newer. Source verification uses full Git history. The raw journals include warmups, mixed observations, same-executable controls, and sampled memory.

~~~sh
D=validation/performance/m4-qwen-decode-control-20261204
python3 -B -S "$D/short_score.py" "$D/short"
python3 -B -S "$D/short_verify_sources.py" "$D/short"
python3 -B -S -m unittest discover -s "$D" -p test_short_control.py
~~~

For a new M4 experiment, build the two ordinary servers using #108’s http_collect.py and the full A/B revision IDs in its http-protocol.json. Run short_collect.py ordinary, build the separate diagnostic binaries with short_build.py, then run short_collect.py diagnostic using the same snapshot and a fresh output directory. Preserve the ordinary binary manifests. Place both journals and the diagnostic build record together before scoring. Here `$ORDINARY_RUN` and `$DIAGNOSTIC_RUN` hold the new timed outputs, and `$DIAGNOSTIC_BUILDS` is the directory produced by short_build.py.

~~~sh
mkdir "$SHORT_ARCHIVE"
cp "$ORDINARY_RUN/ordinary.jsonl" "$DIAGNOSTIC_RUN/diagnostic.jsonl" "$DIAGNOSTIC_BUILDS/diagnostic-builds.json" "$SHORT_ARCHIVE/"
python3 -B -S "$D/short_score.py" "$SHORT_ARCHIVE"
python3 -B -S "$D/short_verify_sources.py" "$SHORT_ARCHIVE"
~~~
