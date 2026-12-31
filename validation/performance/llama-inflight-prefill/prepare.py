# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Generate the three corpus inputs and check both servers' token sequences."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from stagger import http, require


def prompts(corpus, length):
    prompts = http.prompts(corpus, length)
    docs = json.loads(corpus.read_text())["evaluation_documents"]
    text = " ".join(d["text"] for d in docs[4:] + docs[:4])
    words = ((text + " ") * 7).split()
    count = {64: 54, 1024: 875}[length]
    prompts["C"] = " ".join(words[:count]) + (" and" if length == 1024 else "")
    return prompts


def write_inputs(output, model, exes):
    require(len(exes) == 2, "need both builds")
    here = Path(__file__).resolve().parent
    known = json.loads((here / "inputs.json").read_text())
    output.mkdir()
    for length in (64, 1024):
        letters = prompts(here.parents[2] / "validation/quality/corpus.json", length)
        ids = {}
        for letter, text in letters.items():
            key = letter + str(length)
            data = text.encode()
            require(sha256(data).hexdigest() == known[key]["sha"], "prompt drift")
            for exe in exes:
                raw = subprocess.check_output(
                    [exe, "tokenize-hf", "-hf-model", model, "-context", "2048",
                     "-prompt-file", "-"], input=data)
                row = json.loads(raw)
                seq = row["token_ids"]
                digest = sha256(json.dumps(seq, separators=(",", ":")).encode()).hexdigest()
                require(row["text"] == row["prompt"] == text and len(seq) == length and
                        digest == known[key]["ids"], "token sequence")
                ids[letter] = seq
            (output / (key + ".txt")).write_bytes(data)
        require(ids["A"][:-1] == ids["B"][:-1] and ids["A"][-1] != ids["B"][-1]
                and ids["A"][0] == ids["C"][0] and ids["A"][1] != ids["C"][1],
                "unexpected common prefix")
    (output / "manifest.json").write_bytes((here / "inputs.json").read_bytes())


if __name__ == "__main__":
    write_inputs(Path(sys.argv[1]), Path(sys.argv[2]), list(map(Path, sys.argv[3:])))
