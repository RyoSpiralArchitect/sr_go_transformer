# Shared sends and per-worker notification on Apple M4

## Question

When four equal Gate/Up jobs are issued in succession, does routing each job to its own worker reduce the first/third send bias, and does it improve ordinary decode? This is a measurement of a grouped projection candidate. No production changes or promotion on this screen.

Freeze Go 1.27.1, the [grouped candidate](../../candidate.txt), Apple M4, GOMAXPROCS 4, Llama 3.2 3B Q4-mixed, one session and the same 1,024-token FP16 KV parent. In every timed replay use the same seven greedy forwards and 28 layers. For each Gate/Up dispatch, send four jobs of 64 paired tiles each, covering the same four disjoint 2,048-row ranges. Keep the arithmetic, order of operations within each range, completion channel of capacity four and four completion receives. No stealing, worker affinity or inline fourth job.

## Four routes

Use one executable per mode. Select the route before decode, with one four-worker executor active at a time. Start the same number of workers outside the timed interval for every replay and reuse them throughout all seven forwards. Match send loops by preselecting destination channels.

| Arm | Worker receive | Gate/Up destinations | Other parallel kernels |
| --- | --- | --- | --- |
| Q | Single input | One shared queue of capacity 4 | Shared |
| S | Select between shared and private | Same shared queue | Shared |
| D | Same select as S | Four private queues of capacity 1 | Shared |
| P | Single input | Four private queues of capacity 1 | Private |

D/S isolates the Gate/Up destination at a matched receive cost. S/Q estimates the effect of listening on two queues when all jobs use the shared queue. D/Q includes both changes. P/Q compares the two single-input topologies over the entire executor. Changes in P cannot be attributed solely to Gate/Up. The sum of active input capacities is four in Q and P. The select variants have both sets of buffers available. Use a single shared completion queue in all four.

## Measurement

Run G1, T1, T2, G2 in fresh processes, one resident at a time. G uses normal Go scheduling and monotonic wall clocks. T omits all per-job timing, traces and thread pinning. In each process warm up all four arms once and run the [previous balanced quartet schedule](../panel.py) with I,R,C,V mapped to Q,S,D,P. Include one adjacent same-arm pair per arm per process. Each arm appears three times per quartet position in each process. Across both passes cover all 24 execution orders. Exclude controls and warmups from matched estimates. Check signatures for every replay including warmups.

In G use the previous 24 range plans, one for each matched quartet. Permute physical ranges identically within the quartet. Each range occurs seven times in each position per forward. For private Gate/Up queues rotate worker identity by plan index modulo four, fixed for each replay. Verify actual worker, range and tile count. In T use fixed order 0123 with identity routing. G and T run separately. Record per-job times relative to a common clock just before the loop. Bracket every send with clock reads and time entry into and return from the callback. Record the end of the join. Where a worker starts before the send returns, retain the signed difference. A Go channel has no directly observed handoff timestamp.

The primary diagnostic is callback entry minus the timestamp immediately before that job's send. Report per-position median and p95, latest share for positions 0 and 2, and the per-dispatch difference of mean lags for those positions minus 1 and 3. Show both passes. Also report the latest absolute callback start and last finish relative to the dispatch, start spread, send durations, starts before return, ties and worker/range distributions. Break ties by earliest send and report the unique-only estimate. Use nearest-rank p95. Compare latest lag, latest start and total dispatch through join summed over 196 calls per replay by paired ratios. Lower bias alone is insufficient if all jobs wait longer. Treat correlated dispatches as descriptive.

In T compare median step, total and maximum via the median of 24 paired time ratios, with wins, both passes, both relative orders, steps above 100 ms and absolute worst. Show throughput for seven sequential forwards. Report same-arm controls and allocations separately. For a replication candidate require typical and total ratios at most 1.01, maximum at most 0.98 with at least 16/24 wins and maximum ratios below 1 in both passes and both relative orders, no additional >100 ms steps. Require D to pass against S and Q, and P against Q. Retain all other outcomes. Independent confirmation is required before adoption.

## Guards

Check the archived source, executable, model and snapshot hashes. Require exact logit digests, token IDs, positions, KV digest and size in every replay and verify the untouched parent at exit. Use the [load stabilization rule](../recovery.md), including 30 seconds before launch, 10 seconds after each load, at least 30% free memory and no new swap-outs outside loads. Record the change at each load. Require stable power source, low power off. Prefer AC for a qualifying run. If only battery is available, a full stable battery run is descriptive only, with at least 30% battery before launch and a 20% stop. Keep any partial attempts and never splice across them. Stop on any drift. Only a fresh complete AC run can supersede an interrupted or battery-only run.
