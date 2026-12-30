# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify saved M4 Llama prefix files without loading either model."""
import argparse
from hashlib import sha256
import math
from pathlib import Path
import struct

from compare import CELLS, load, probe, reference, require

LAYERS, KV_DIM, PAGE, VOCAB = 28, 1024, 32, 128256
ROW_BYTES = KV_DIM * 2
PLANE_BYTES = ROW_BYTES * PAGE


def live_kv(source, sessions, pages):
    # Files are session/page/layer/plane/token. The reference digest visits
    # session/layer/token, alternating key and value for each live token.
    digest = sha256()
    for batch in range(sessions):
        for layer in range(LAYERS):
            for page in range(pages):
                index = (batch * pages + page) * LAYERS + layer
                source.seek(index * 2 * PLANE_BYTES)
                block = memoryview(source.read(2 * PLANE_BYTES))
                require(len(block) == 2 * PLANE_BYTES, "truncated KV page")
                for start in range(0, PLANE_BYTES, ROW_BYTES):
                    digest.update(block[start:start+ROW_BYTES])
                    start += PLANE_BYTES
                    digest.update(block[start:start+ROW_BYTES])
    return digest.hexdigest()


def verify_snapshot(folder, sessions, prefix):
    require((sessions, prefix) in CELLS and prefix % PAGE == 0, "invalid snapshot")
    path = folder / "snapshots" / f"{sessions}-{prefix}.bin"
    export = load(folder, f"export-{sessions}-{prefix}.json")
    prep, endpoint = export["prepare"], export["endpoint"]
    ref = reference(sessions, prefix)
    require(probe.sha(path) == export["file_sha256"], "snapshot digest mismatch")
    require(prep["prompt_sha256"] == ref["prompt_sha256"] and
            (prep["sessions"], prep["prefix"]) == (sessions, prefix) and
            prep["positions"] == endpoint["positions"] == [prefix] * sessions, "wrong prefix")
    with path.open("rb") as source:
        digest = live_kv(source, sessions, prefix // PAGE)
        require(source.tell() == endpoint["kv_bytes"] and
                digest == endpoint["kv_sha256"] == prep["kv_sha256"], "KV mismatch")
        size = sessions * VOCAB * 4
        logits = source.read(size + 1)
        require(len(logits) == size and sha256(logits).hexdigest() ==
                endpoint["first_logits_sha256"] == prep["first_logits_sha256"], "logit mismatch")
        ids = []
        for batch in range(sessions):
            row = struct.unpack_from(f"<{VOCAB}f", logits, batch * VOCAB * 4)
            require(all(map(math.isfinite, row)), "nonfinite first logits")
            ids.append(row.index(max(row)))
        require(ids == endpoint["ids"] == [seq[0] for seq in ref["decode"]["token_ids"]], "first token mismatch")
        return ids


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    folder = cli.parse_args().folder
    for sessions, prefix in CELLS:
        print(sessions, prefix, verify_snapshot(folder, sessions, prefix))
