# Can the same four jobs finish attention as well?

This is a new, separate screen. The first handoff diagnostic showed little opportunity for brief polling once QKV was combined. Test whether removing the intervening join and dispatch can eliminate a further 28 four-worker launches per forward. No polling in any arm. Keep the primary [worker trial](../protocol.md) intact.

| Arm | Gate/Up | Q, K, V | Attention | Expected calls per target forward |
| --- | --- | --- | --- | ---: |
| M | Separate | Separate | Separate | 225 |
| A | Together | Separate | Separate | 197 |
| C | Together | Together | Separate | 141 |
| F | Together | Together | Same lane as its QKV | 113 |

M uses the main branch's dispatch pattern within a matched experimental binary. It is not a measurement of a released executable. Use the same Llama 3.2 3B Q4-mixed weights, 1,024-token single-session FP16 KV parent, grouped revision, Go 1.27.1, four workers and seven greedy forwards. Each lane of F owns six query and two KV heads throughout projection, RoPE, conversion and attention. Keep the three narrow input checks and original arithmetic. Use a reusable shadow of the current layer's last KV page (128 KiB). Stage disjoint head ranges. Commit only the new row after every lane joins and the entire row has passed the existing FP16 range check. Preserve invalid-row errors and all earlier pages. Do not retain borrowed blocks or caches. Include scratch size in accounting.

## Design

Use two new resident processes. Measure ordinary elapsed and process CPU as in T, with no job clocks or worker probes. Require new executors per replay, fixed row order and a single shared input. Use [the same balanced quartets](../../panel.py) mapping I,R,C,V to M,A,C,F. Cover all 24 permutations and eight same-arm controls at the target. For a first control use a single 128-token session. For a second use two 1,024-token sessions. These controls must bypass both Llama singleton changes. In each pass use four cyclic rotations of MACF for each control, reversing every order in pass two. Warm each arm once per cell. Run short, target, dual in pass one and dual, target, short in pass two. Verify each parent before switching. Exclude only designated warmups and same-arm repeats from timing comparisons.

Use a separate test trace over one warmup quartet and MACF then FCAM on the target. Check measured receiver waits and wakeups against the four job budgets. Reuse the same model, snapshot and signature checks, 60 s initial stable AC preflight, 30 s hold before collection, 10 s hold after loading, 30% minimum free memory, normal power, no swap-out growth outside model loading. Retain every attempt on interruption. Ignore trace timings for the speed decision.

## Decision

Compare C/A and F/C for incremental effects, A/M, C/M and F/M for the dispatch patterns and F/A for both changes together. Report paired medians, both passes, both relative orders, CPU cost, maxima and >100 ms counts. A material candidate for follow-up must reduce wakes per forward by at least 10% and meet the same time and CPU screen as the [first trial](../protocol.md) against M. Require seven-forward time within 5% of M for both controls and exact output parity everywhere. A further improvement by F over C needs the same screen against C. No mainline change from this trial. The result reflects the whole change, including the shadow page, parallel rotary transforms and changed cache locality.
