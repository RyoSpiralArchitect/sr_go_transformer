# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build both ordinary command lines and freeze a token-identical text input."""

from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.confirm import direct, run
from resident import FILES, prior, probe, require

FLAGS = [
    "-context",
    "1152",
    "-weight-format",
    "q4-mixed",
    "-weight-mib",
    "8192",
    "generate",
    "-kv-format",
    "f16",
    "-kv-mib",
    "1024",
    "-threads",
    "4",
    "-temperature",
    "0",
    "-repeat-penalty",
    "1",
    "-seed",
    "1",
    "-max-tokens",
    "64",
    "-json",
]


def build(folder, arm, ref):
    env = probe.isolated_go_environment()
    require(probe.command("go", "version", env=env) == ref["go"], "toolchain")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)
        data = subprocess.check_output(
            ["git", "archive", ref["revision"], "--", "cmd/monolith", "go.mod", "go.sum"],
            cwd=HERE.parents[7],
        )
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for m in archive:
                if m.isfile():
                    p = src / m.name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(archive.extractfile(m).read())
        require(prior.all_digests(src) == ref["sources"], "source drift")
        main = src / "cmd/monolith/monolith.go"
        if arm == "F":
            main.write_text(direct.direct(main.read_text()))
            subprocess.run(["gofmt", "-w", main], check=True)
        require(probe.sha(main) == ref["diagnostic"]["runtime"], "runtime drift")
        subprocess.run(
            ["go", "build", "-trimpath", "-buildvcs=false", "-o", folder / arm, "./cmd/monolith"],
            env=env,
            cwd=src,
            check=True,
        )
    return dict(binary=probe.sha(folder / arm), runtime=ref["diagnostic"]["runtime"])


def tokens(folder, model, arm, text):
    output = subprocess.check_output(
        [folder / arm, "infer", "local", "-dir", model, "-context", "8192", "tokens", "-prompt-file", "-"],
        input=text.encode(),
        env=probe.isolated_go_environment(),
        timeout=60,
    )
    reply = json.loads(output)
    require(reply["prompt"] == text, "prompt modified")
    return reply["token_ids"]


def prepare(folder, model):
    require(all(probe.sha(model / name) == digest for name, digest in FILES.items()), "wrong local model")
    builds = {a: build(folder, a, ref) for a, ref in run.manifests().items()}
    docs = json.loads(prior.CORPUS.read_text())["evaluation_documents"]
    words = (" ".join(d["text"] for d in docs) + " ").split() * 8
    # Search whole words without assuming that token boundaries match words.
    lo, hi = 0, len(words)
    while hi - lo > 1:
        n = (lo + hi) // 2
        if len(tokens(folder, model, "M", " ".join(words[:n]))) <= 1024:
            lo = n
        else:
            hi = n
    text = " ".join(words[:lo])
    deficit = 1024 - len(tokens(folder, model, "M", text))
    require(0 <= deficit <= 8, "word boundary")
    text += " and" * deficit
    ids = tokens(folder, model, "M", text)
    require(len(ids) == 1024 and ids == tokens(folder, model, "F", text), "prompt tokens")
    with (folder / "prompt.txt").open("x") as f:
        f.write(text)
    record = dict(
        builds=builds,
        flags=FLAGS,
        corpus_sha256=probe.sha(prior.CORPUS),
        words=lo,
        padding=deficit,
        prompt_sha256=probe.sha(folder / "prompt.txt"),
        prompt_tokens=len(ids),
        ids_sha256=sha256(json.dumps(ids).encode()).hexdigest(),
    )
    with (folder / "config.json").open("x") as f:
        print(json.dumps(record, indent=2), file=f)
    print("prepared", len(ids), "tokens", lo, "words", deficit, "padding", flush=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
