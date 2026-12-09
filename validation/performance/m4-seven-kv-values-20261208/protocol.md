# NEON value accumulation for shared FP16 attention

Compare baseline c4d980ca3c61255dc609031e97213f5820dbee51 with page-local NEON value accumulation in the existing three-plus-four-head FP16 attention path on Darwin arm64. Limit the candidate to attention lengths 1,024–2,048 inclusive. Keep the score and softmax passes, worker scheduling, and KV representation intact. Every output dimension must retain the baseline's FP32 rounding in ascending token order.

Preflight correction before timing: the compiler emits scalar `FMADDS` for value accumulation. Separate multiply and add failed `TestSevenKVGroupsMatchPerHead` at element 0 (`bd69f2a9` vs `bd69f2ab`). The measured candidate uses vector `VFMLA` to match the scalar fused operation. The frozen panel and thresholds are unchanged.

Use the Qwen2.5-0.5B-Instruct Q4-mixed snapshot and the fixed-KV seven-call schedule from the singleton Q8 head study. Preserve both ordinary order medians and same-arm controls. Require exact full logits, all token IDs and final live KV in each cell. For 1,024 tokens with one session require paired median B/A at most 0.98, at least six of eight wins and both order medians at most one. For two sessions, which can also execute the candidate, require at most 1.05.

If fixed KV passes, run the prior ordinary HTTP first-to-eighth-token collector at 128 and 1,024 prefix tokens with one session. Keep the existing output and 5% guard checks. At 1,024 require paired median B/A at most 0.98, at least three of four wins and both order medians at most one. Both screens are required to select the candidate as the default. Preserve the first completed comparison, including any failed gate.
