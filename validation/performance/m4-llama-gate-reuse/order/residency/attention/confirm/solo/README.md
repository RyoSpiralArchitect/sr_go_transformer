# Llama decode with one private model at a time

**The comparison stopped after the first four of eight process pairs.** There is no pass or fail on elapsed performance. The second pass is absent. Its first load was prevented by the memory guard.

This [separate comparison](protocol.md) keeps the original unmodified main and handoff executables from the [first two-model attempt](../memory.md). Every process loads its own copy of the complete model. A fresh process separates the two arms. There is no shared mapping. This trades the shared layout for more time between measurements. Loading time is excluded.

## Preserved first pass

All 64 replays, including warmups, matched logit hashes, generated IDs, final positions, KV digest and size in all three cells. Parent checks passed. The [preflight](settle.jsonl) and the [journal](journal.jsonl.gz) record AC power and unchanged swap-outs at 71,556. Free memory reached a low of 34% while a model was running.

After process eight exited, available memory went from 42% to 43%. The immediate pre-launch check read 42%, below the required 43%. The final load entry records that check. The ninth process never started. The runner performed no retries.

These are individual first-pass observations. Each elapsed value is the median of three seven-forward sums at 1,024 tokens with one session. The last column compares the corresponding medians of process CPU sums.

| Pair | Order | M, ms | F, ms | Elapsed change | CPU change |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | MF | 717.27 | 716.29 | −0.14% | +2.19% |
| 2 | FM | 764.95 | 751.57 | −1.75% | +0.73% |
| 3 | FM | 729.88 | 731.21 | +0.18% | +0.68% |
| 4 | MF | 730.62 | 715.63 | −2.05% | +0.45% |

F took less wall time in three of the four pairs. CPU time rose in all four. Among 84 target steps per arm, 78 in M and 72 in F exceeded 100 ms. The two slowest target steps by arm were 128.60 ms in M and 128.45 ms in F. The short and dual controls also remain incomplete. The scorer retains process medians and raw counts, omits the paired estimates and sets the screen to null. No observations enter the [mapped score](../result.json).

## Reproduce

Start in the checkout root. Check the [score](result.json) without the model.

~~~sh
set -eo pipefail
D=validation/performance/m4-llama-gate-reuse
R="$D/order/residency"
Y="$R/attention/confirm"
S="$Y/solo"
python3 -B -S "$S/results.py" | cmp - "$S/result.json"
~~~

For a fresh comparison, follow the [fixed parent setup](../../../reproduce.md) through snapshot verification, set OUT to the resulting private directory and LLAMA_SNAPSHOT to the pinned local directory. Stage the original two binaries with a full Git checkout and Go 1.27.1 on Apple M4. Keep every attempt outside the repository.

~~~sh
SRC=$(mktemp -d)
git archive 88eee2245fdace17c27868da74b98098492a4f0a | tar -xf - -C "$SRC"
P=$(mktemp -d)
ln -s "$OUT/snapshots" "$P/snapshots"
GIT_DIR=$(git rev-parse --absolute-git-dir) GIT_WORK_TREE="$SRC" \
  python3 -B -S "$SRC/$Y/direct.py" "$P"
for arm in M F; do cmp "$P/$arm.json" "$Y/interrupted/$arm.json"; done
python3 -B -S "$D/order/channels/settle.py" "$P"
python3 -B -S "$S/sequence.py" "$P" "$LLAMA_SNAPSHOT"
python3 -B -S "$S/results.py" "$P"
~~~
