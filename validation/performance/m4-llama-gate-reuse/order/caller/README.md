# Let the caller compute the fourth range

**Keep the four sends.** In this test the cost of reaching the last callback start grew more than the time saved on the final join. The [protocol](protocol.md) was fixed after seeing the unlocked position effect and before trying this variant.

Both variants use the same four-worker executor. Q queues all four jobs. A queues three jobs, computes the fourth on the dispatching goroutine and waits for three completions. No goroutine is added and the other kernels use the existing executor. Each executable supports both variants, selected outside the timed interval.

## Ordinary decode

T ran without job clocks or worker locking in the original range order. Both fresh processes used 12 mixed pairs with the second process reversing every pair. Each replay measured the same seven greedy forwards.

| A relative to Q | Median paired change | A faster |
| --- | ---: | ---: |
| Median step | +1.76% | 10/24 |
| Total | +0.47% | 11/24 |
| Maximum step | +2.43% | 10/24 |

Positive values mean A took longer. A had 23 steps above 100 ms out of 168, versus 18 for Q. Both pass medians for the typical step were worse (+2.05%, +1.26%). The maximum changed by +3.94% in the first pass and −1.44% in the second. The single largest observations were 275.30 ms for A and 119.43 ms for Q. Same-arm total ratios ranged from 0.996 to 1.221. This was a noisy screen and missed the criteria for further validation.

## Diagnostic

G measured each callback in a separate unlocked build. It used the full [range crossover](../README.md) with the same range sequence within a pair. It verified that the fourth job always ran on the caller in A and never did in Q. The following ratios compare the sums across each pair of seven-forward replays.

| A relative to Q | Median paired change | A faster |
| --- | ---: | ---: |
| Until the latest callback started | +45.84% | 1/24 |
| From last callback end through join | −11.99% | 22/24 |
| Send loop through join | +1.74% | 6/24 |

The first two intervals are components of the third. The fourth job was last in 656 of 4,704 calls in A and 688 in Q. A reduction in join overhead did not improve whole-dispatch time. The diagnostic and ordinary controls belong to separate panels.

All 120 replays including controls and warmups matched the parent logit digests, IDs, positions and KV. All power checks reported AC and normal mode. Free memory stayed at or above 37% and swap-outs remained at 197,812. The [journal](journal.jsonl.gz) and [result](result.json) preserve timings and guards.

## Reproduction

From the repository root, replay without a model.

~~~sh
D=validation/performance/m4-llama-gate-reuse
python3 -B -S "$D/order/caller/evaluate.py" | cmp - "$D/order/caller/result.json"
~~~

For a fresh experiment use the [order panel setup](../README.md) through snapshot verification, with a new private OUT on AC. The build race-checks both delivery paths under all 24 permutations and compares the output rows against separate Gate and Up calls.

~~~sh
python3 -B -S "$D/order/caller/build_pair.py" "$OUT"
python3 -B -S "$D/order/caller/paired.py" "$OUT" "$LLAMA_SNAPSHOT"
python3 -B -S "$D/order/caller/evaluate.py" "$OUT"
~~~
