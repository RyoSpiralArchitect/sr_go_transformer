# Resident tile fixture

The collector prepares a page-aligned 4,064-token prefix and records its prompt, first-logit and live-KV digests immediately. Each replay then forks the cache, supplies the final 32 actual corpus tokens, and records the resulting 4,096-token logits and committed KV. An ordinary replay also forks that 4,096-token cache and runs seven decode forwards.

`prefillSelected` returns a borrowed slice of workspace logits. A later tile may overwrite the storage referenced by the parent's saved first logits. The parent KV remains at position 4,064. Every ordinary replay therefore computes fresh logits from its own 32-token tile before decoding. A direct `decode` command on the 4,064-token parent after a tile would combine the wrong logits and cache position. Use the frozen collector schedule to replay this measurement. Its only decode operation is the one inside `runTile`, paired with the newly produced fork.

The original stage and interrupted ordinary manifests are `A.json` and `B.json`. Corrected ordinary manifests are in `ordinary/`. The corrected comparison uses the same production sources, model, prompts, event order and thresholds. The interrupted journal, worker stderr and cause are archived in `attempt1/`.

Rebuild the stage with `tile.py`, and build the two ordinary binaries with `tile_v2.py`. Both collectors require the pinned toolchain and model on an Apple M4. After collection, `python3 -B -S tile_score.py pairs tile` replays the journals offline from the study directory. `python3 -B -S tile_sources.py tile` reconstructs all compiled input hashes from full Git history.
