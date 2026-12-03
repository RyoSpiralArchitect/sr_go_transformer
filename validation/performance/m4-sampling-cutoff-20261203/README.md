# Skip ineligible top-k history lookups

With a finite repetition penalty of at least one, a token's raw logit is an upper bound on its adjusted logit. Once the top-k heap fills, the sampler skips the history lookup when the raw logit is at or below the worst retained score. Ascending token ID resolves ties in favor of the earlier entry. Every logit still goes through the finiteness check. Arm A was the released bounded-heap sampler. Arm B adds the cutoff and passed both measurements. [Source identities](production-sources.json) · [Decision](decision.json)

## Sampler

The existing Go benchmark uses seeded synthetic logits and a history of 256 IDs. Each fresh test process sampled 200 times at each vocabulary size with top-k 40, temperature 0.8, top-p 0.95 and repetition penalty 1.1. Eight A/B pairs balanced both execution orders on an Apple M4 with Go 1.27.1 and `GOMAXPROCS=4`. Each row reports time per sample. The ratio column is the median of the eight within-pair ratios. [Benchmark driver](sampler_bench.py) · [Measurements](bench.jsonl)

| Vocabulary | A median (µs) | B median (µs) | B/A paired median | B faster |
| ---: | ---: | ---: | ---: | ---: |
| 258 | 5.73 | 5.21 | 0.855 | 7/8 |
| 32,768 | 223.70 | 36.27 | 0.162 | 8/8 |
| 50,257 | 338.19 | 50.69 | 0.150 | 8/8 |
| 151,936 | 992.55 | 136.34 | 0.138 | 8/8 |

At all four sizes the median paired differences in bytes and allocations per sample were zero. [Sampler results](bench-score.json)

The original sampler journal contains the order and measurements. Host attribution comes from the collection environment. The collector checked the executables against the manifest pinned before the run in `e9733b1`. Rebuilding both benchmark binaries reproduced those hashes. The archive verifier pins the original manifest and journal digests. Fresh runs also check the CPU and record the host, executable hashes, revisions and collector digest in the journal header. [Original benchmark manifest](bench-binaries.json)

## End-to-end generation

Each of two waves started fresh A and B servers with the same Qwen2.5-0.5B-Instruct snapshot, Q4-mixed weights, FP16 KV cache and four kernel workers. One local client sent sequential requests without prefix caching. Both seeds warmed each server before timing. Each request used the same 28-token prompt and generated 16 tokens. Elapsed time covers the full HTTP request, prefill, decode, sampling and receipt of the response. The second wave reversed the server startup order, pair sequence and within-pair order. [Model hashes and protocol](http-protocol.json)

Among 16 mixed pairs, B was faster in 13. The median within-pair latency fell **2.77%**, with decreases in both waves and both execution orders. The median absolute variation across the eight same-binary pairs was 1.40%. For each of the two seeds, both servers returned byte-identical responses throughout the run. The separate median latencies were 1.297 s for A and 1.243 s for B. These measurements cover one M4, one model and prompt, and sequential requests. [HTTP journal](http.jsonl) · [Scored results and generated tokens](http-score.json)

## Reproduce

Replay from the repository root with Python 3.10 or newer. To compare the published runtime against the selected sources, set `PUBLICATION_REV` to the tip of the PR or merge that first introduced this study on the target branch.

~~~sh
study=validation/performance/m4-sampling-cutoff-20261203
python3 -B -S -m unittest discover -s "$study"
python3 -B -S "$study/verify_publication.py" "$PUBLICATION_REV"
~~~

For a fresh run, use a full checkout with both measured commits, an Apple M4 and Go 1.27.1 for darwin/arm64. Ensure the Go module dependencies are cached and point `QWEN_SNAPSHOT` at the model directory whose files match the protocol. The drivers verify all four executable hashes before timing. [Server binaries](binaries.json) · [Benchmark binaries](bench-binaries.json)

~~~sh
set -eu
study=validation/performance/m4-sampling-cutoff-20261203
out=$(mktemp -d)
export GOMAXPROCS=4 GOENV=off GOTOOLCHAIN=local GOWORK=off
export GOPROXY=off GOSUMDB=off HF_HUB_OFFLINE=1
for arm in A B; do
  rev=$(python3 -B -S -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]]["revision"])' "$study/binaries.json" "$arm")
  mkdir "$out/$arm"
  git archive "$rev" -- cmd go.mod go.sum | tar -xf - -C "$out/$arm"
  (
    cd "$out/$arm"
    go build -trimpath -buildvcs=false -o monolith ./cmd/monolith
    go test -c -trimpath -buildvcs=false -o bench ./cmd/monolith
  )
done
python3 -B -S "$study/sampler_bench.py" run "$out/A/bench" "$out/B/bench" "$out/bench.jsonl"
python3 -B -S "$study/http_gate.py" run "$QWEN_SNAPSHOT" "$out/A/monolith" "$out/B/monolith" "$out/http"
python3 -B -S "$study/http_gate.py" score "$out/http/events.jsonl"
~~~
