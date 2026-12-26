# Fewer worker wakeups in Llama decode on M4

**Keep the shared blocking pool.** In this experiment combining QKV lowered projection time, while polling increased CPU time. Combining Q, K and V removed 56 dispatches per forward. C reduced observed wakeups by 28.43% relative to A. The paired improvement in elapsed time fell short of the [predeclared criteria](protocol.md).

The [channel experiment](../channels/README.md) found similar startup delays with shared and dedicated queues. This follow-up holds the shared queue, four workers, row order and arithmetic fixed. Each replay starts from the same Llama 3.2 3B Q4-mixed single-session FP16 KV parent at 1,024 tokens and runs seven greedy forwards. All arms use the [grouped Gate/Up candidate](../../candidate.txt). A is the internal control. See the [separate attention experiment](attention/README.md) for a comparison including main's dispatch pattern.

| Arm | Receive after completion | QKV dispatches per layer | All dispatches per forward |
| --- | --- | ---: | ---: |
| A | Block | 3 | 197 |
| W | Poll briefly | 3 | 197 |
| C | Block | 1 | 141 |
| B | Poll briefly | 1 | 141 |

W and B allow three of the four workers to check the shared channel for a short window after eligible jobs. The loop checks time every 16 attempts and falls back to blocking at 12 µs or 4,096 attempts. It skips the first receive and the windows after Gate/Up and the vocabulary head. C and B let each worker job project one quarter of Q, K and V before a single join, keeping the three input scans. The four jobs need not run on four distinct physical cores.

## Untraced timing

T runs without job probes. The table shows the median of 24 within-quartet ratios minus one. For each seven-forward replay we compute the median step, sum of elapsed times, maximum step and sum of process CPU times. A win means a lower elapsed sum. Each pass and each relative order contains 12 comparisons.

| Pair | Median step | Seven forwards | Wins | Pass 1 / 2 | Numerator earlier / later | Max step | CPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| W/A | +0.81% | +1.68% | 4 | +1.59 / +3.90% | +1.72 / +1.61% | +2.13% | +2.74% |
| C/A | −0.89% | −0.94% | 15 | −0.08 / −1.27% | −1.19 / −0.05% | −0.56% | −0.27% |
| B/A | −0.37% | +0.07% | 12 | +0.53 / −0.22% | +0.23 / −0.21% | +0.48% | +1.18% |
| B/C | +0.52% | +0.63% | 8 | +0.33 / +0.97% | +0.63 / +0.83% | +1.13% | +1.52% |
| B/W | −0.82% | −1.10% | 19 | −0.88 / −2.47% | −1.08 / −1.34% | −1.52% | −1.22% |

The primary comparisons are against A. W spent more CPU time for the same work. C missed both the 1% and 16-win thresholds and had more slow steps. Adding polling to C also increased CPU time. The incremental comparison B/W uses the slower polling baseline.

| Arm | Forwards/s | Pass 1 / 2 | >100 ms of 168 | Worst, ms | User / system CPU, s | CPU / wall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 9.31 | 8.07 / 10.99 | 80 | 139.80 | 58.919 / 0.678 | 3.30 |
| W | 9.13 | 8.10 / 10.45 | 95 | 143.03 | 60.433 / 0.731 | 3.32 |
| C | 9.21 | 7.99 / 10.88 | 88 | 146.48 | 59.270 / 0.566 | 3.28 |
| B | 9.08 | 7.96 / 10.55 | 88 | 196.05 | 60.393 / 0.627 | 3.30 |

Aggregate throughput divides 168 by the elapsed sum. It includes every slow step in the mixed quartets. The sum for C was 18.234 s against 18.054 s for A, reversing the small paired median gain. All arms sped up between passes. Eight same-arm repeats ranged from −21.98% to +14.03% in elapsed time. The spread limits the precision of small differences. The CPU clock covers the entire process and brackets each forward, including Go runtime work. CPU / wall estimates average busy cores. No energy measurement was made.

## Worker observations

In G, every dispatch records four send-to-callback lags and elapsed time through join. The lag column is the mean of the largest of the four lags per QKV dispatch. The QKV time column sums all QKV dispatch durations per forward, then averages over the mixed replays.

| Arm | Jobs caught by polling / windows | Longest QKV lag, µs | QKV time, ms |
| --- | ---: | ---: | ---: |
| A | 0 / 0 | 21.82 | 13.51 |
| W | 10,014 / 84,672 | 19.39 | 14.58 |
| C | 0 / 0 | 26.20 | 12.70 |
| B | 4,542 / 56,448 | 26.18 | 12.44 |

C reduced the paired sum of worst QKV lags by 59.59% in 24/24 comparisons because there were fewer dispatches, even though the mean lag per dispatch rose. The paired sum of QKV times through join fell 8.12% with 21/24 wins. W shortened the paired lag sum by 18.47% while increasing QKV time by 5.35%. These clocks include overlap and diagnostic overhead. They cannot be subtracted from untraced decode times. Polling caught 11.83% of W's windows and 8.05% of B's windows. A window is counted on the preceding job and a hit on the job received.

In a separate trace of the T executable, count only receives that blocked, became runnable on an owner send and then ran. The two measured replays per arm cover 14 forwards. Delay is the median and nearest-rank p95 from runnable to running. It excludes time before the wakeup.

| Arm | Jobs / forward | Wakes in pass 1 / 2 | Wakes / forward | Change vs A | Delay, µs |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 788 | 5,516 / 5,515 | 787.93 | — | 7.10 / 26.30 |
| W | 788 | 5,170 / 5,084 | 732.43 | −7.04% | 6.14 / 24.64 |
| C | 564 | 3,947 / 3,948 | 563.93 | −28.43% | 7.30 / 27.20 |
| B | 564 | 3,862 / 3,835 | 549.79 | −30.22% | 6.21 / 35.14 |

C eliminated 224 wakeups per forward with no reduction in delay per remaining wakeup. Polling on top of C eliminated another 14.14 per forward, increasing ordinary CPU time by 1.52%. With warmups included, a separate sender-side count agreed on all 55,294 job wakeups. Another 48 wakes came from closing the channel. The Go 1.27.1 trace showed the executor's close method directly. The reducer accepts that frame as well as a runtime close frame and rejects ambiguous senders. These observations describe traced scheduling. They cannot establish untraced wait times or physical core placement.

## Audit

The first two collections stopped on post-load swap growth. The third stopped on a power change. The [first stop](restart.md), [second stop and load amendment](paired-loads.md) and [AC restart](power-restart.md) remain in the archive and are excluded in full. The completed experiment used one untraced resident for T1 and T2, then one diagnostic resident for G1 and G2. Passes within a mode share a model process. Every replay creates a new executor. A third process traced the T executable separately.

All 240 untraced or diagnostic replays and 12 traced replays matched the pinned logit hashes, IDs, positions, KV digest and size. The parent matched after both passes of each mode and at trace exit. Free memory stayed at or above 40% during the main panel and 36% during the trace. AC disappeared briefly during the trace preflight. The timer restarted and the entire trace ran after a fresh 60 s stable AC window. Swap-outs held at 36,380 during both completed runs. The staged checks exercise worker shutdown and job counts, unsafe input fallback and bitwise Q4 parity under the race detector. No production source changed in this follow-up.

See the [score](result.json), [timing journal](journal.jsonl.gz), [wakeups](trace/wakeups.jsonl.gz) and [reproduction instructions](reproduce.md).
