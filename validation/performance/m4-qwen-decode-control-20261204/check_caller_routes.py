#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Exercise Generate and the serving scheduler, observing only the two forward entries."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CANDIDATE = "9498acfc12d16a324aae09cf22f1beaf2fb4bd8f"


def run(revision):
    revision = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options",
                                        revision+"^{commit}"], cwd=ROOT, text=True).strip()
    archive = subprocess.check_output(["git", "archive", revision, "--", "go.mod", "go.sum", "cmd/monolith"], cwd=ROOT)
    fixture = HERE / "caller_routes_test.go.txt"
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for member in tar:
                if not member.isfile() or member.name.endswith("_test.go"):
                    continue
                path = home / member.name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(tar.extractfile(member).read())
        pkg = home / "cmd/monolith"
        source = pkg / "monolith.go"
        original = source.read_bytes()
        text = original.decode()
        for method, flag in (("prefillPrompt", "true"), ("prefillSelected", "false")):
            pattern = rf"^func \(m \*Model\) {method}\(.*\) \(\[\]float32, error\) \{{$"
            text, count = re.subn(pattern, lambda m: m.group()+"\n\trecordCallerRoute("+flag+", caches, chunks)", text, flags=re.M)
            if count != 1:
                raise ValueError("expected one production entry for " + method)
        source.write_text(text)
        shutil.copyfile(fixture, pkg / "caller_routes_test.go")
        completed = subprocess.run(["go", "test", "-v", "-trimpath", "-buildvcs=false", "-count=1",
                                    "-run", "^TestLongPromptCallers$", "./cmd/monolith"], cwd=home,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if completed.returncode:
            raise RuntimeError(completed.stdout)
    cells = []
    for caller, n, width, prefill, grouped, decode in re.findall(r"^ROUTE (generate|http) (\d+) (\d+) (\d+) (\d+) (\d+)$",
                                                                completed.stdout, re.M):
        cells.append(dict(caller=caller, prompt_tokens=int(n), prefill_width=int(width), prefill_forwards=int(prefill),
                          long_prompt_entries=int(grouped), one_row_decodes=int(decode)))
    if len(cells) != 4:
        raise ValueError("incomplete caller route test")
    digest = lambda b: hashlib.sha256(b).hexdigest()
    return dict(revision=revision, go=subprocess.check_output(["go","version"],text=True).strip(),
                production_sha256=digest(original), instrumented_sha256=digest(text.encode()),
                fixture_sha256=digest(fixture.read_bytes()), driver_sha256=digest(Path(__file__).read_bytes()), cells=cells)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--revision", default=CANDIDATE, help="candidate or release revision containing the long-prompt dispatch")
    print(json.dumps(run(p.parse_args().revision), indent=2))
