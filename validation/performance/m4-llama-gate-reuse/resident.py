# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Build uninstrumented runtimes and export Llama prefix snapshots."""
from contextlib import contextmanager
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "m4-key-scores"
sys.path.insert(0, str(PREVIOUS))
from profile_driver import phase

BASE = "8d8f0c73c9d7f6b7251e8a9d2bb642a24c1a3f04"
FILES = json.loads((PREVIOUS / "llama/result.json").read_bytes())["files"]
CELLS = ((1, 128), (1, 1024), (2, 1024))
require, prior, probe = phase.require, phase.prior, phase.probe


def build(revision, folder, arm, *, instrument=None, thread_clocks=False):
    binary = folder / arm
    env = probe.isolated_go_environment()
    if thread_clocks:
        env["CGO_ENABLED"] = "1"
    require(probe.command("go", "version", env=env) == prior.VERSION, "compiler mismatch")
    with phase.fixed.staged_sources(revision) as (src, record):
        fixture = src / "cmd/monolith/fixed_resident_test.go"
        text = fixture.read_text()
        for old, new in (("trialLongest = 4096", "trialLongest = 1024"),
                         ("4096, \"q4-mixed\", 512<<20", "8192, \"q4-mixed\", 1024<<20"),
                         ("24, 896, 14, 2, 64", "28, 3072, 24, 8, 128"),
                         ("c.Vocab != 151936", "c.Vocab != 128256")):
            text = phase.replace(text, old, new)
        fixture.write_text(text)
        fixture = src / phase.FIXTURE
        fixture.write_text(phase.replace(fixture.read_text(), "req.Prefix != 4096", "req.Prefix != 128"))
        if instrument is not None:
            record["diagnostic"] = instrument(src)
        record["fixture_files"] = {p.name: probe.sha(p) for p in fixture.parent.glob("fixed*test.go")}
        record.pop("compiled_sha256")
        subprocess.run(["go", "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary,
                        "./cmd/monolith"], cwd=src, env=env, check=True)
    record["binary_sha256"] = probe.sha(binary)
    prior.save(folder / f"{arm}.json", record)


@contextmanager
def worker(folder, model, arm, label):
    env = dict(probe.isolated_go_environment(), MONOLITH_RESIDENT_MODEL=str(model),
               MONOLITH_RESIDENT_CORPUS=str(prior.CORPUS), MONOLITH_FIXED_SNAPSHOTS=str(folder / "snapshots"))
    record = json.loads((folder / f"{arm}.json").read_bytes())
    require(probe.sha(folder / arm) == record["binary_sha256"], "binary mismatch")
    with (folder / f"{label}.log").open("xb") as log:
        child = prior.Resident(folder / arm, env, log)
        try:
            ready = child.receive(240)
            require(ready["shape"] == [28, 3072, 24, 8, 128] and ready["workers"] == 4
                    and ready["format"] == "f16" and not ready["instrumented"], "wrong resident")
            yield child
            require(child.request("quit") == {"stopped": True} and child.proc.wait(30) == 0, "exit")
        finally:
            child.stop()


def prepare(folder, model):
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "expected M4")
    require(all(probe.sha(model / name) == digest for name, digest in FILES.items()), "wrong model")
    snapshots = folder / "snapshots"
    snapshots.mkdir(exist_ok=True)
    if not (folder / "A.json").exists():
        build(BASE, folder, "A")
    require(json.loads((folder / "A.json").read_bytes())["revision"] == BASE, "baseline differs")
    candidate = (HERE / "candidate.txt").read_text().strip()
    if not (folder / "B.json").exists():
        build(candidate, folder, "B")
    require(json.loads((folder / "B.json").read_bytes())["revision"] == candidate, "candidate differs")
    pending = []
    for sessions, prefix in CELLS:
        snapshot = snapshots / f"{sessions}-{prefix}.bin"
        manifest = folder / f"export-{sessions}-{prefix}.json"
        if manifest.exists():
            expected = json.loads(manifest.read_bytes())["file_sha256"]
            require(probe.sha(snapshot) == expected, "saved export differs")
        else:
            if snapshot.exists():
                snapshot.rename(snapshot.with_suffix(f".incomplete-{time.time_ns()}"))
            pending.append((sessions, prefix))
    if not pending:
        return
    with worker(folder, model, "A", f"builder-{time.time_ns()}") as child:
        for sessions, prefix in pending:
            req = dict(op="export", sessions=sessions, prefix=prefix)
            child.proc.stdin.write(json.dumps(req).encode() + b"\n")
            child.proc.stdin.flush()
            result = child.receive(5400)
            require(probe.sha(folder / "snapshots" / f"{sessions}-{prefix}.bin") == result["file_sha256"], "bad export")
            prior.save(folder / f"export-{sessions}-{prefix}.json", result)
            print("exported", sessions, prefix, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    prepare(args.folder.resolve(), args.model.resolve())
