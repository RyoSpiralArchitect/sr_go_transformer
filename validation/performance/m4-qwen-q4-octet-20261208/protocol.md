# Eight-output Q4 Gate/Up protocol

Compare the #114 production tree against an eight-output tile for Gate and Up in the existing four-worker Qwen singleton path on Apple M4. Each output uses the unchanged signed-nibble expansion, FP32 FMA and reduction order. Gate and Up still each write their full output vectors. The normal activation remains after the worker join. Each matrix requires 608 native calls instead of 1,216 per layer when the new path is eligible.

Use the canonical Q4-mixed Qwen2.5-0.5B-Instruct snapshot with FP16 KV. Reuse the #113 fixed-KV and HTTP collectors and thresholds. One-session fixed KV at 1,024 tokens requires a paired median ratio at most 0.98, six wins among eight mixed pairs and both order medians at most one. The two-session control allows 1.05. Verify every full-logit signature, token ID, final position and KV digest.

A passing fixed-KV screen triggers ordinary eight-token HTTP confirmation at 128 and 1,024 tokens with one session. Require the usual 5% paired guard and all outputs from #111, plus at least 2% shorter median first-to-eighth latency at 1,024, three wins among four pairs and both order medians at most one. Preserve the same-arm controls and failed trials. Only both passing stages support changing the default.
