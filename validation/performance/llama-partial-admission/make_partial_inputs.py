# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Create inputs that diverge inside the leader's first committed chunk."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


def make(root, out, model, servers):
    if len(servers) != 2:
        raise ValueError("two servers required")
    old = json.loads((root / "manifest.json").read_text())
    out.mkdir()
    short = (root / "A64.txt").read_text()
    long = (root / "A1024.txt").read_text()
    prompts = {k: (root / (k + ".txt")).read_text() for k in ("A64", "B64", "C64", "A1024")}
    prompts.update(H64=short.replace(" beside ", " near ", 1),
                   J64=short.replace(" visitors ", " children ", 1),
                   K1024=long.replace("evening, a ", "evening. A ", 1))
    seen, index = {}, {}
    for key, text in prompts.items():
        n = int(key[1:])
        data = text.encode()
        for exe in servers:
            answer = subprocess.check_output(
                [exe, "tokenize-hf", "-hf-model", model, "-context", "2048",
                 "-prompt-file", "-"], input=data)
            row = json.loads(answer)
            ids = row["token_ids"]
            if row["text"] != text or row["prompt"] != text or len(ids) != n or seen.setdefault(key, ids) != ids:
                raise ValueError("tokenization " + key)
        a = seen["A" + str(n)]
        shared = next((i for i in range(n) if a[i] != ids[i]), n)
        record = dict(ids=sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest(),
                      length=n, shared=shared, sha=sha256(data).hexdigest(), words=len(text.split()))
        if key in old and record != old[key]:
            raise ValueError("base drift " + key)
        print(key, n, shared, flush=True)
        index[key] = record
        (out / (key + ".txt")).write_bytes(data)
    if {j: index[j]["shared"] for j in ("H64", "J64", "K1024")} != {"H64": 8, "J64": 15, "K1024": 63}:
        raise ValueError("unexpected divergence")
    (out / "manifest.json").write_text(json.dumps(index, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    make(*map(Path, sys.argv[1:4]), list(map(Path, sys.argv[4:])))
