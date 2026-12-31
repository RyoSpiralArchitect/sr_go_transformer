# Paired Llama streams on Apple M4

This study compares unmodified [#120](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/137576f30150a4578f3e56d25a9a65979009b3a2)
with [one opt-in policy](https://github.com/RyoSpiralArchitect/sr_go_transformer/commit/fcf9b9fb57ca0f11f3bb94c9acb8d80140c8c624).
The earlier [sharing study](../llama-inflight-prefill/), [mixed head
trial](https://github.com/RyoSpiralArchitect/sr_go_transformer/pull/124)
and [terminal split](../llama-prompt-suffix/) each keep their original
failed controls. All observations here come from a fresh experiment.

**The combined policy passed the [predeclared checks](protocol.txt).**
For requests sharing all but the last input token, the second client
received its first token sooner in every paired comparison. The first
client also improved in every such comparison. For different prompts
the second client's first-token time barely changed. The
[decision](decision.json) applies to these workloads on this machine.

## Policy and limits

Both requests run on one actor with four kernel workers. The server
never delays a request to find a peer. An operator can enable
[`-coalesce-prefill`](../../../docs/PREFIX_CACHE.md#in-flight-reuse)
inside a single trust boundary. Matching prompts can have distinguishable
latency. Keep the option off across unrelated tenants.

- For two aligned prompts the actor computes common full chunks once.
  When the last chunks both contain at least 16 rows and match through
  the penultimate ID, it shares those rows too. Each request still gets
  its own final logit row and independent sampling. This costs one extra
  tick relative to stopping sharing before the whole final chunk.
- On a native Darwin arm64 build, when two one-row inputs need only one
  logit row, a four-worker actor can use four-output tiles on the
  128,256 × 3,072 Q8 vocabulary matrix. This also helps when the
  prompts have no usable common prefix. Single requests, disabled
  engines and two selected outputs keep the ordinary head selection.
- The policy is passed per model call. The first implementation grew
  the executor from 120 to 128 bytes and failed the footprint test.
  The measured revision keeps 120 bytes, with no change to the test.

This compares the entire policy with the reference. The two paths apply
to different schedules. A matched pair that decodes together never uses
the mixed head. The disjoint prompts cannot share this prefill work.

## Ordinary HTTP measurements

A and B share every ID except the final one. A and C share only BOS.
Both servers use the same local Llama 3.2 3B checkpoint, Q4-mixed
weights, FP16 KV, four Go Ps, no persistent prefix snapshots and eight
greedily generated tokens per client. The second client preconnects and
samples the server about 20 ms after the leader starts. That sample
showed the first tick in progress. The client then aims to send at
40 ms. We have no second server-state sample at the instant of sending.
The client measures first tokens from each request's own send. The time
to both eighth tokens starts at the first send. Gaps are within a stream.
Reported changes are medians of ratios of paired observations.
[Protocol](protocol.txt) · [Reproduction](replay.md)

### 64 tokens per request

| Input | Pairs | Leader first | Follower first | Leader eighth | Both eighth | Leader max gap | Either max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared through 63 | 12 | −35.2% | −51.4% | −29.0% | −43.7% | −4.1% | −5.1% |
| Different after BOS | 8 | +0.7% | −0.3% | −0.3% | −0.7% | −12.9% | −16.4% |
| Single | 8 | −6.7% | — | −8.6% | — | −8.2% | — |

For matching prompts the median leader first token moved from 3.613 to
2.288 s, the follower from 4.700 to 2.242 s and the later eighth event
from 5.409 to 3.049 s. Each improved in 12/12 pairs. The follower's
paired ratio was 0.488 in the first wave and 0.481 in the reverse wave.
For the 40 staggered sends the observed delays were 41.31–49.12 ms. Single requests
use neither new path, so their changes do not demonstrate an isolated
single-stream speedup.

The disjoint group kept its median gaps within the limits. Individual
pauses remain. In the reverse wave's CA pair 5 the largest gap went from
111.24 to 284.60 ms. In the enabled arm this occurred between the
follower's third and fourth events, after the leader finished. Its
counter delta recorded zero GC cycles. This observation cannot identify
the cause of that pause. The reference also had a 330.2 ms gap in
the first wave's BA pair 1.

### 1,024 tokens per request

| Input | Pairs | Leader first | Follower first | Leader eighth | Both eighth | Leader max gap | Either max gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared through 1,023 | 4 | −46.6% | −49.2% | −46.1% | −48.5% | −4.5% | −4.5% |
| Single | 2 | −2.6% | — | −2.8% | — | −11.0% | — |

With matching prompts the median leader first token moved from 61.310 to
32.757 s, the follower from 64.040 to 32.715 s and the later eighth event
from 64.759 to 33.536 s. Each improved in 4/4 pairs. The follower's
ratios were 0.524 and 0.505 in the two server startup orders. All eight
staggered sends started 40.22–43.05 ms after the first. The leader's
largest individual gap ratio was 1.057. Median single-request first
tokens moved from 33.523 to 32.623 s. This small long-input check only
covers matching and single requests. There is no long disjoint sample.

## Separate actor and numerical checks

The actor timer starts after both inputs have been prepared and holds
the second admission back for one compute tick. It compares the same
binary with the policy off and on. Among 12 matched pairs the first
events improved by 33.2% on the leader and 50.4% on the follower. Both
eighth events arrived 43.7% sooner. Each improved in all 12 pairs. The
leader's maximum gap ratio was 1.025. For 12 unrelated pairs that ratio
was 0.932 and the follower's first event ratio was 0.981. Four pairs
admitted simultaneously form a separate diagnostic.

An independent probe verified all 80 full float32 logit rows, committed
FP16 KV digests, positions, generated IDs, text and reasons over ten
streams. AC and CA used the mixed head exactly seven times each and
shared no inputs. AB and BA used it zero times. Both the actor and
ordinary server checked submission, completion, resource release and
physical accounting.

| Matched tokens per client | Computed rows | Copied by candidate | Ticks | Allocated KV | Float scratch bytes |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 128 → 65 | 63 | 19 → 12 | 17.5 → 21 MiB | 4,959,744 → 2,993,664 |
| 1,024 | 2,048 → 1,025 | 1,023 | 46 → 39 | 224 → 231 MiB | 8,907,264 → 8,907,264 |

These are high-water marks of fresh engines. Both arms reserve the
entire independent six or 66 pages. Concurrent decode holds more KV
pages at once. The resident short servers reached 4,959,744 scratch
bytes after unrelated requests. Peak process RSS including loading
was 1,971–1,996 MiB for the reference and 1,974–2,000 MiB for the
candidate on the short waves. At 1,024 those ranges were 2,180–2,208
and 2,188–2,211 MiB respectively. All four waves ran on AC without
swapout growth. The minimum free memory reading during a wave was 44%.

The original host logs cover the complete probes and waves. The replay
checks the sequence, sample intervals, Go test completion and both server
exits. Historical preflight readings lack timestamps and the two Go probe
logs lack a separate process exit code. The exact preflight duration
and those exit codes cannot be recovered from these records.
