# Direct comparison with the main revision

The [dispatch screen](../protocol.md) compares routes in one binary, with new workers on each replay. Confirm F against the actual main sources only if it passes the wake, time, CPU and control checks against M. Keep this result independent of that screen.

Build two binaries from the pinned package trees in the [original comparison](../../../../protocol.md). M uses the main revision unchanged. F uses the grouped Gate/Up candidate with only the direct four-job QKV-through-attention path added for the eligible singleton. Keep the three narrow-input scans, transactional 128 KiB scratch and native math. All other attention paths use the original fallback. No runtime arm switch, worker clock, dispatch counter or tracing. Both use the same test fixture with process CPU reads around the seven elapsed intervals. Reclaim temporary loader memory before signaling ready, outside measurements. Run bitwise boundary and overflow tests with the race detector.

Use a 60 s initial stable period with at least 50% free memory, AC, normal power and no new swap-outs. Hold for another 30 s. Load one resident at a time, M then F, with a ten-second hold after each. Retain the two residents to allow adjacent comparisons, with **one** decoding at any time. Require at least 30% free memory and no new swap-outs from the first check including both loads. Check power and memory between replays. Use the same Llama 3.2 3B Q4-mixed file hashes, Go 1.27.1, four workers and FP16 KV parents. Stop and retain the whole journal if a guard fails.

Run the cells short, target, dual and then dual, target, short, reloading and verifying the immutable parent each time. Use one warmup per resident per cell and pass. Require the exact full signature even on warmups and same-arm repeats. Exclude only those from the paired estimates. In the first pass, run these sequences of pairs.

- Target (one session at 1,024) uses MF FM MM FM MF FF FM MF MF FM MF FM FF MF FM MM.
- Controls (one at 128 and two at 1,024) use FM MF MF FM.

In pass two exchange M and F in every pair, including warmups. Each pass has 12 mixed target pairs, two MM and two FF controls, and four mixed pairs at each bypass cell. Keep a single executor per binary across all its replays. Passes test order and time within the same two processes. Use medians of within-pair F/M ratios for elapsed and process CPU time per seven forwards, median step and maximum. Report wins, both passes and both orders. Include raw throughput, worst step and counts over 100 ms.

For confirmation require at least 2% lower paired elapsed time at the target, at least 18/24 wins, gains in both passes and both orders, CPU and maximum ratios at most 1.01, and no increase in steps over 100 ms. Require both bypass elapsed ratios at most 1.05. Preserve the outcome regardless of direction. Even a pass needs ordinary end-to-end testing and review before a default change.
