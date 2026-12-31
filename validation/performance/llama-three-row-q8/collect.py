# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Run one guarded study stage. Keep separate folders for every attempt."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import time

import checks
from checks import need
import study

TEST = {"bits": "TestConcurrentStudy", "isolated": "TestQ8Study", "actor": "TestConcurrentStudy"}
# Canonical digests of the revision, source inventory, plan and executable
# in observations.json.gz. The isolated test uses the numerical binary.
BUILDS = {"bits": "1a4ebca3696617b027617ba3ebc094bd18f219e43843cb803c597a2230d0a653",
          "actor": "131c11cc083351b539fae15e070926531e79c0cc4827ddb349fcafd9f5465c55"}


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode()


def write(path, obj):
    with path.open("xb") as stream:
        stream.write(canonical(obj))


def check_build(record, kind):
    need(sha256(canonical(record)).hexdigest() == BUILDS[kind], "unexpected build identity")


def assets(model, inputs):
    import screen
    original = screen.admission.load()[0]["model"]
    reference = screen.reference()
    need(json.loads((inputs / "manifest.json").read_bytes()) == reference[0], "input manifest")
    need(all(study.digest(inputs / (k + ".txt")) == r["sha"] for k, r in reference[0].items()),
         "prompt text changed")
    hashes = {k: study.digest(model / k) for k in sorted(original)}
    need(hashes == original, "model hashes")
    return dict(model=hashes, inputs=reference[0])


def verify_build(folder, revision, kind):
    record = json.loads((folder / "build.json").read_bytes())
    check_build(record, kind)
    need(record["revision"] == revision and record["program"] == study.digest(folder / "program.test")
         and record["plan"] == study.digest(folder / "plan.json")
         and json.loads((folder / "plan.json").read_bytes()) == study.plan(kind), "build or plan")
    for path, digest in record["source"].items():
        need(study.digest(folder / "src/cmd/monolith" / path) == digest, "changed study source")
    return record


def completed(parent, ref):
    """Reject partial runs even if their Go output and host samples pass."""
    import screen
    names = ("build.json", "before.json", "after.json", "result.json")
    need(parent is not None and all((parent / name).is_file() for name in names),
         "missing prerequisite completion files")
    check_build(json.loads((parent / "build.json").read_bytes()), "bits")
    expected = canonical(dict(inputs=ref[0], model=screen.admission.load()[0]["model"]))
    need(all((parent / name).read_bytes() == expected for name in ("before.json", "after.json")),
         "prerequisite assets differ from the admission reference")
    return (parent / "result.json").read_bytes()


def numerical_result(vectors):
    return dict(streams=42, logits=336, inputs=len(vectors), distinct_inputs=len(set(vectors)),
                default_calls=14, new_calls=20, slots=4)


def check_bits(parent, ref):
    import mac_probe
    stored = completed(parent, ref)
    captures = checks.numerical(mac_probe.read_run(parent / "run", TEST["bits"])["rows"], ref)
    private = parent / "vectors"
    vectors = checks.private_inputs(private, captures)
    need(json.loads((private / "rows.json").read_bytes()) == captures, "captured rows")
    need(stored == canonical(numerical_result(vectors)), "numerical stored result mismatch")
    return captures, vectors


def check_isolated(parent, ref, captures, vectors):
    import mac_probe
    stored = completed(parent, ref)
    rows = mac_probe.read_run(parent / "run", TEST["isolated"])["rows"]
    result = checks.isolated(rows, ref, captures, vectors)
    need(stored == canonical(result), "isolated stored result mismatch")
    need(not result["missed"], "isolated Q8 gate missed, stop")
    return result


def wait_host(parent, seconds):
    import mac_probe
    stop = time.monotonic() + seconds
    with (parent / "readiness.jsonl").open("x", buffering=1) as log:
        while True:
            sample = mac_probe.sample(parent)
            print(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(), **sample)), file=log)
            if mac_probe.safe(sample, sample["swapouts"], True):
                return
            need(time.monotonic() < stop, "host not ready")
            time.sleep(6)


def prerequisites(args, ref):
    if args.stage == "bits":
        return None, None
    captures, vectors = check_bits(args.bits, ref)
    if args.stage == "actor":
        check_isolated(args.isolated, ref, captures, vectors)
    return captures, vectors


def launch(args):
    import mac_probe
    import screen
    name = args.stage
    ref = screen.reference()
    captures, vectors = prerequisites(args, ref)
    parent = args.folder.resolve()
    folder = args.build.resolve()
    mode = "actor" if name == "actor" else "bits"
    build = verify_build(folder, args.revision, mode)
    parent.mkdir(mode=0o700)
    write(parent / "build.json", build)
    write(parent / "before.json", assets(args.model, args.inputs))
    env = dict(PATH=os.environ["PATH"], GOMAXPROCS="4", HF_HUB_OFFLINE="1",
               CONCURRENT_INPUT=str(args.inputs.resolve()), GATE_MODEL=str(args.model.resolve()),
               CONCURRENT_PLAN=str(folder / "plan.json"))
    if name == "bits":
        private = parent / "vectors"
        private.mkdir(mode=0o700)
        env["STUDY_INPUTS"] = str(private)
    if name == "isolated":
        env["STUDY_INPUTS"] = str((args.bits / "vectors").resolve())
    wait_host(parent, args.wait)
    # A readiness wait can last minutes. Check the inputs to this stage again.
    need(prerequisites(args, ref) == (captures, vectors), "prerequisites changed while waiting")
    verify_build(folder, args.revision, mode)
    print("preflight", name, datetime.now(timezone.utc).isoformat(), flush=True)
    run = mac_probe.collect(parent / "run", folder / "program.test", TEST[name], env)
    verify_build(folder, args.revision, mode)
    write(parent / "after.json", assets(args.model, args.inputs))
    need(assets_equal(parent), "changed model or prompts")
    if name == "bits":
        captures = checks.numerical(run["rows"], ref)
        vectors = checks.private_inputs(private, captures)
        write(private / "rows.json", captures)
        result = numerical_result(vectors)
    elif name == "isolated":
        result = checks.isolated(run["rows"], ref, captures, vectors)
    else:
        result = checks.actor(run["rows"], ref)
    write(parent / "result.json", result)
    print(name, json.dumps({k: v for k, v in result.items() if k != "ms"}), flush=True)


def assets_equal(folder):
    return study.digest(folder / "before.json") == study.digest(folder / "after.json")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stage", choices=list(TEST))
    for k in ("repo", "model", "inputs", "build", "folder"):
        ap.add_argument(k, type=Path)
    ap.add_argument("revision")
    ap.add_argument("--bits", type=Path)
    ap.add_argument("--isolated", type=Path)
    ap.add_argument("--wait", type=int, default=0)
    args = ap.parse_args()
    study.paths(args.repo)
    launch(args)
