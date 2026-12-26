# Full-shape generation without trained weights

**The 64-token response digests and all six boundary checks matched.** Both executables use the pinned production sources and a [test-only synthetic fixture](shape.go.txt). The [protocol](protocol.md) checks dispatch boundaries and the ordinary Go Generate call. It does not time the code or load any pretrained model or tokenizer files. It cannot resolve the [incomplete real CLI comparison](../cli/README.md).

The fixture has 28 identical blocks backed by the same read-only Q4 arrays. The input and output tables have 128,256 rows. Only the first 256 input rows have nonzero weights. The output starts one row later in the same table. This makes the deterministic greedy output exercise changing IDs. The tokenizer uses the Llama-style beginning marker with a one-byte vocabulary and no merges. The input consists of the marker and 1,023 bytes. Both executables used the default M4 Q4 kernels with a 1 GiB Go memory target.

The [first version](first/README.md) generated only one distinct ID in M and failed the requirement for changing tokens. The revised fixture uses 1/4 for the embedding and head table scale. Its first run stopped on a power change before M returned a response. The final untimed run started on battery with a 50% charge floor. Its M executable and all six M boundary results match the stopped run exactly. Neither earlier attempt supplied any completion to the final comparison.

Both runs ended at 64 tokens with 64 distinct IDs. The serialized completion SHA-256 was `ed55b929e6eead958da4e2f15fb1669100fffd9b663597b607180fcf5f9eaf95`.

## Route boundaries

Each forward uses a fresh workspace and an artificial prefix containing a nonzero preceding KV row. The harness compares all 128,256 logits and the new FP16 key and value rows for all 28 layers by digest. Tests inspect the presence of the candidate's extra scratch page after the call. There are no dispatch counters in either runtime.

| Attention length | Workers | Input rows | M scratch | F scratch | Logits and KV |
| ---: | ---: | ---: | ---: | ---: | --- |
| 1,023 | 4 | 1 | 0 | 0 | Equal |
| 1,024 | 4 | 1 | 0 | 128 KiB | Equal |
| 2,047 | 4 | 1 | 0 | 128 KiB | Equal |
| 2,048 | 4 | 1 | 0 | 0 | Equal |
| 1,024 | 2 | 1 | 0 | 0 | Equal |
| 1,024 | 4 | 2 | 0 | 0 | Equal |

In the single-row 1,024 case the two-worker and four-worker results also agreed. The two-row case is a single session. It exercises the prompt fallback. The scratch measurement covers only the additional page.

## Verify

Use the [receipts](result.json) to check signatures without a Go build. For a fresh run use a full checkout, Go 1.27.1, AC power and the same CPU backend. Set OUT to an empty private directory. No model download is required. The initial local launch outside the checkout stopped at TestMain because it could not find go.mod. The collector now starts the test binary inside the checkout. The fixture and runtime are unchanged.

~~~sh
set -eo pipefail
D=validation/performance/m4-llama-gate-reuse
T="$D/order/residency/attention/confirm/functional"
python3 -B -S "$T/check.py" | cmp - "$T/result.json"
OUT=$(mktemp -d)
python3 -B -S "$T/check.py" "$OUT" > "$OUT/result.json"
cmp "$OUT/result.json" "$T/result.json"
~~~
