# Following a channel wakeup through Go's scheduler

**The delay was still visible after the receivers became runnable.** Across all 1,568 measured Gate/Up dispatches the fourth receiver resumed on the same Go P that issued its wakeup. In 1,566 dispatches it was also the first goroutine to transition from runnable to running on the P where the sender blocked for completion.

This is a supplementary observation of the [four delivery routes](../README.md) using the existing T executable with the Go test trace flag. The [plan](protocol.md) was written after the first callback measurements. All routes used identity ordering, one Llama 3.2 3B session and four workers. Each replay ran seven forwards over 28 layers. We discarded one warmup quartet from estimates and retained QSDP and PDSQ. The trace changes timing. All ordinary decode claims use the separate untraced panel.

## Runnable to running

The table gives medians in µs for the four sends. Each route included 392 complete dispatches. The last columns count dispatches with the largest lag on the first or third send and dispatches where receivers started fourth, second, then the remaining two in either order. The measured traces had no ties on either measure.

| Route | Send 1 | Send 2 | Send 3 | Send 4 | Longest 1 or 3 | First two 4 → 2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Q · shared | 13.952 | 5.760 | 13.024 | 0.192 | 391 | 390 |
| S · shared with select | 15.040 | 5.760 | 12.128 | 0.192 | 392 | 389 |
| D · private Gate/Up | 16.320 | 5.760 | 12.320 | 0.192 | 392 | 389 |
| P · private throughout | 13.664 | 5.760 | 12.800 | 0.192 | 391 | 391 |

## Where receivers resumed

For each channel send we recorded the receiver's transition from waiting to runnable and its first subsequent transition to running. We kept the Go P associated with each event long enough to compare the two. A P is a Go scheduling resource. These events do not establish which physical CPU or core type ran a goroutine.

The following exploratory counts come from the same trace. The first column counts fourth receivers that ran on the issuing P. The second counts fourth receivers that ran next on the P where the sender blocked for the join. The last two columns count receiver starts where that P transitioned from idle to running between receiver wakeup and start.

| Route | Same P, send 4 | Next on join P, send 4 | P activated, sends 1–3 | P activated, send 4 |
| --- | ---: | ---: | ---: | ---: |
| Q | 392/392 | 391/392 | 1,176/1,176 | 0/392 |
| S | 392/392 | 392/392 | 1,167/1,176 | 0/392 |
| D | 392/392 | 392/392 | 1,176/1,176 | 0/392 |
| P | 392/392 | 391/392 | 1,171/1,176 | 0/392 |

Among the first three sends, 4,690 of 4,704 starts included an intervening P activation. None of those receivers started on the P issuing their wakeup. For Q, median wakeup-to-activation intervals for sends 1–3 were 12.896, 4.800 and 12.768 µs. For P they were 12.640, 4.800 and 11.648 µs among starts with an activation. The fourth receiver had no intervening activation in any route.

In this pinned Go toolchain the channel send path can ready a waiting goroutine through `goready`. The runtime can put a newly readied goroutine in the local `runnext` slot and displace the previous occupant. This is consistent with the fourth receiver starting first. No trace event directly exposes that slot. The reason for the recurring second-place start of send 2 remains open. See Go 1.27.1 under `src/runtime/chan.go` (`send`) and `src/runtime/proc.go` (`goready`, `ready`, `runqput`, `runqget`).

## Coverage and replay

Each cohort of four executor workers is identified by its creation events. A send requires a `Waiting → Runnable` transition with both `chansend1` and `sendGate` on the sender stack. We close each burst at the first subsequent channel receive wait in that dispatch. The first running event for each target determines the measured lag. Slot labels require four distinct targets. Private arms also require that receiver order match worker creation order.

All 6,272 measured wakeups were matched. In the S warmup one dispatch had only three observed wakes. Its incomplete group is retained without inferred positions. All 12 replays matched the pinned signatures and KV. AC, normal power, a minimum 36% free memory and 319,540 unchanged swap-outs were observed.

[Compact wakeups](wakeups.jsonl.gz) store worker creation index, relative wake and start times in ns from the first observed wake, same-P flag, intervening activation offset from the wake (−1 if absent), and a flag for starting next on the join P. Logical IDs and raw host traces stay outside the repository. Offline replay verifies this projection and the [guard journal](trace-run.jsonl). Re-extraction requires the original private trace and the same Go toolchain.

~~~sh
D=validation/performance/m4-llama-gate-reuse/order/channels
python3 -B -S "$D/runtime/score_trace.py" | cmp - "$D/runtime/result.json"
~~~

To collect a new trace use a fresh private OUT containing the verified snapshots and T executable from the [main procedure](../README.md). Keep the raw trace private.

~~~sh
set -eo pipefail
python3 -B -S "$D/settle.py" "$OUT"
python3 -B -S "$D/runtime/observe.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/runtime/extract.py" "$OUT" | gzip -n -9 > "$OUT/wakeups.jsonl.gz"
python3 -B -S "$D/runtime/score_trace.py" "$OUT"
~~~
