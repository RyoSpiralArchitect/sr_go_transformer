# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Replay the numerical and timing gates without loading a model."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import tempfile

import checks
from checks import need
import collect
import study

HERE = Path(__file__).resolve().parent
REVISION = "0a02e8f6a9147e4db1c7cfbf00de7a9f566876d7"
RECORD = "677f859e0f5879df511985267a161f4b7a9199a1c1eb1151da2579d06583ad38"
FIRST_WAIT = "9d1c915f8baf0c0c52d9dad3df99716a97ec42a357aec7874e7f814115a2ef52"


def verify_wait(rows):
    need(len(rows) == 297 and rows[0]["elapsed_us"] == 0 and
         rows[-1]["elapsed_us"] == 1_801_060_665 and
         all(a["elapsed_us"] < b["elapsed_us"] for a, b in zip(rows, rows[1:])),
         "initial readiness coverage")
    need(min(r["load_one"] for r in rows) == 13.92578125, "initial load minimum")


def load():
    decision = HERE / "decision.json"
    need(not decision.exists() and not decision.is_symlink(), "diagnostics cannot authorize a release")
    wait = (HERE / "initial-wait.jsonl.gz").read_bytes()
    need(sha256(wait).hexdigest() == FIRST_WAIT, "changed readiness observations")
    verify_wait([json.loads(r) for r in gzip.decompress(wait).splitlines()])
    manifest = (HERE / "study.json").read_bytes()
    need(sha256(manifest).hexdigest() == RECORD, "study manifest")
    record = json.loads(manifest)
    for name, digest in record["files"].items():
        path = HERE / ("measured/collect.py.txt" if name == "collect.py" else name)
        need(study.digest(path) == digest, "changed study file " + name)
    data = json.loads(gzip.decompress((HERE / "observations.json.gz").read_bytes()))
    for mode in ("bits", "actor"):
        collect.check_build(data["builds"][mode], mode)
    return data, record


def replay(stage, item):
    import mac_probe
    # The original reader checks the five readiness samples, the start
    # and end of the run, gaps, test duration, Go PASS and exit status.
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)
        (path / "host.jsonl").write_text(item["host"])
        (path / "output.log").write_text(item["log"])
        run = mac_probe.read_run(path, collect.TEST[stage])
    host = run["host"]
    need(0 <= run["pre"][0]["at"] <= 1 and host[1]["at"] - host[0]["at"] <= 1,
         "launch coverage")
    need(all(3 <= b["at"] - a["at"] <= 4 for a, b in zip(host[1:-2], host[2:-1])),
         "run coverage")
    return run["rows"]


def evaluate(data):
    import screen
    ref = screen.reference()
    assets = dict(inputs=ref[0], model=screen.admission.load()[0]["model"])
    expected = sha256((json.dumps(assets, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
    rows = {}
    for stage, trial in data["runs"].items():
        need(trial["before"] == trial["after"] == expected, "model and prompt digests")
        mode = "actor" if stage == "actor" else "bits"
        build = data["builds"][mode]
        plan = (json.dumps(study.plan(mode), indent=2) + "\n").encode()
        need(build["revision"] == REVISION and build["program"] == trial["program"]
             and build["plan"] == sha256(plan).hexdigest(), "revision, schedule or executable")
        rows[stage] = replay(stage, trial)
    captures = checks.numerical(rows["bits"], ref)
    need(data["captures"] == captures, "captured activation hashes")
    result = checks.isolated(rows["isolated"], ref, captures, data["vector_digests"])
    scores = {"isolated": result}
    required = {"bits", "isolated"}
    if not result["missed"]:
        required.add("actor")
        scores["actor"] = checks.actor(rows["actor"], ref)
    need(set(rows) == required, "stage progression")
    return scores


def verify(data, manifest):
    results = evaluate(data)
    need(results == manifest["results"], "recorded result drift")
    need(manifest["status"] == "diagnostic", "publication request")
    return results


def rebuild(data, output):
    output.mkdir()
    for name in ("bits", "actor"):
        where = output / name
        study.prepare(where, name, REVISION)
        need(collect.verify_build(where, REVISION, name) == data["builds"][name],
             "binary or source drift")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rebuild", type=Path)
    ap.add_argument("--repo", type=Path, default=HERE.parents[2])
    ap.add_argument("publication", nargs="?")
    args = ap.parse_args()
    need(args.publication is None, "diagnostics cannot authorize a release")
    study.paths(args.repo)
    data, record = load()
    results = verify(data, record)
    for name, metrics in results.items():
        print(name, "missed", metrics["missed"])
    if args.rebuild:
        rebuild(data, args.rebuild.resolve())
