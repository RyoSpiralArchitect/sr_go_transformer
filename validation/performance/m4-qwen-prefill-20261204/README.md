# Qwen long-prompt prefill and time to first token on Apple M4

> For offline journal tests on later revisions, [stage the recorded comparison
> tool](../../../docs/INFERENCE_PERFORMANCE.md#replaying-the-december-4-and-8-qwen-journals)
> first. Use the original checkout for historical Git and build commands.

The candidate applies #107’s three- and four-query-head FP16 KV sharing to each eligible row of causal prefill. Qwen2.5-0.5B-Instruct has 14 query heads, two KV heads and a head dimension of 64. Darwin arm64 dispatch requires four lanes, a fixed pool for multi-token calls, one or two sessions, up to 32 tokens per session, a minimum of 1,024 visible positions on every row, and sufficient score space in the existing logits buffer. Each query keeps its own causal boundary. [Previous single-token implementation](https://github.com/RyoSpiralArchitect/sr_go_transformer/pull/107)

Arm A uses the existing prefill dispatch. Arm B enables the multi-row candidate. The release ships **A** and the configurable HTTP deadline. Both 4,096-token TTFT cells passed. The following seven decode calls missed the guard at both session counts, and the 1,024-token single-session HTTP control was slower in both orders. Its paired median exceeded the 1.05 limit (AB 1.2602, BA 1.0392). Its last 32-token chunk begins at position 992, below the candidate’s dispatch threshold. The timings alone do not identify the cause of that control difference. [Release decision](decision.json)

## Where the final tile spends its time

Four instrumented release calls started from independent forks of the same real 4,064-token KV prefix. The 32-token wall time had a median of 1993.69 ms. The timers include worker joins. Each median share is calculated over the four individual ratios. [Tile protocol](tile-protocol.json) · [Diagnostic receipts](tile/diagnosis.jsonl)

| Stage | Median (ms) | Median share |
| --- | ---: | ---: |
| Attention | 1283.92 | 64.2% |
| Layer projections | 684.93 | 34.4% |
| Output head | 5.90 | 0.3% |
| Remaining work | 23.07 | 1.2% |

## Ordinary model forwards

Each mixed pair used uninstrumented production sources and forked the same prefix. Tile time covers the final 32 tokens per session. Decode time covers the following seven one-token forwards. Arm columns are medians over mixed pairs. B/A is the median of the within-pair ratios. The two same-executable pairs supply the timing variation. Adoption required a tile B/A of 0.98 or less with at least three wins in four mixed pairs, and a decode B/A of 1.05 or less at both session counts. [Paired measurements](tile/pairs.jsonl) · [Results and signatures](tile/pairs-result.json)

| Sessions | Operation | A (ms) | B (ms) | Paired B/A | B wins | Same-arm variation | Gate |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | tile | 2252.53 | 1471.62 | 0.6536 | 4/4 | 9.8% | pass |
| 1 | decode | 310.32 | 290.93 | 1.0712 | 1/4 | 5.3% | hold |
| 2 | tile | 4580.20 | 3102.19 | 0.6846 | 4/4 | 5.8% | pass |
| 2 | decode | 483.68 | 526.30 | 1.0886 | 1/4 | 66.2% | hold |

The first ordinary fixture copied a workspace whose worker callback retained its address. Release A stopped after warmup and before the first scored observation. The repair keeps a stable workspace address. Both arms then executed the entire frozen schedule. [First attempt](tile/attempt1/pairs.jsonl) · [Repaired fixture](tile_v2.py)

## Streaming HTTP time to first token

Each wave warmed both server processes once. One or two concurrent loopback clients sent fixed-length prompts with prefix caching disabled and one generated token per request. TTFT ran from immediately before POST until receipt of the first complete SSE token event. The terminal event confirmed prompt length and token identity. Overlapping clients and scheduler tick counts establish that the two-session groups shared at least one prefill tick. The second wave reversed both arm and cell order. [HTTP protocol](http-protocol.json) · [Request receipts](http.jsonl) · [Per-wave results](http-result.json)

| Prompt tokens | Sessions | A slowest (s) | B slowest (s) | Slowest B/A | Mean B/A | Slowest wins | Gate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 128 | 1 | 3.20 | 2.92 | 0.9249 | 0.9249 | 1/2 | pass |
| 128 | 2 | 6.29 | 5.64 | 0.8968 | 0.8968 | 2/2 | pass |
| 1024 | 1 | 28.86 | 33.22 | 1.1497 | 1.1497 | 0/2 | hold |
| 1024 | 2 | 64.70 | 66.00 | 1.0229 | 1.0234 | 1/2 | pass |
| 4096 | 1 | 201.23 | 131.97 | 0.6609 | 0.6609 | 2/2 | pass |
| 4096 | 2 | 400.88 | 285.29 | 0.7107 | 0.7111 | 2/2 | pass |

Columns A and B give the median, across waves, of the slowest request in each group. At 4,096 tokens, both group mean and slowest TTFT needed two wins and a paired median B/A of 0.98 or less. The short controls allowed up to 1.05. Minimum sampled free memory was 67% in ordinary forwards and 63% in HTTP. Both phases recorded zero new system swapouts. The observations cover this model, four-worker host, and two HTTP ordering waves.

## Reproduce

Run the archive checks with Python 3.10 or later from a full checkout. Set PUBLICATION_REV to the Git revision that first published this decision.

~~~sh
D=validation/performance/m4-qwen-prefill-20261204
python3 -B -S -m unittest discover -s "$D"
python3 -B -S "$D/tile_sources.py" "$D/tile"
python3 -B -S "$D/http_collect.py" score "$D"
python3 -B -S "$D/release.py" "$PUBLICATION_REV"
~~~

A fresh live run uses Apple M4, the pinned toolchain, the model files listed in the HTTP freeze and new output directories. The diagnostic uses the original fixture. The ordinary experiment uses the repaired fixture. The HTTP releases both include the reviewed deadline change and use a 30-minute completion timeout. Each HTTP arm has the same prefill function as its corresponding tile arm. [Source revisions and HTTP binaries](http-freeze.json) · [Diagnostic driver](tile.py) · [Ordinary driver](tile_v2.py) · [Streaming driver](http_collect.py)
