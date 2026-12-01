#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Screen a shared WaitGroup completion against the four-worker release on M4."""

import argparse
import json
from pathlib import Path
import subprocess

from score import BUILDS_SHA, PROTOCOL_SHA, score
from trial import HERE, SPEC, probe, replace_once, run

ARCHIVE = HERE / "barrier"
DESIGN_SHA = "fc4e02c5a4bc18adcb69c6b1145f4ea46064f9a429b5ba7c2a5b36602a492650"
BINARIES_SHA = "b24b0034984a02ba3969dc8b1f45cb4e6db395924a27dd42c9b974c668012344"


def design():
    spec = json.loads((ARCHIVE / "protocol.json").read_bytes())
    if (
        probe.sha(ARCHIVE / "protocol.json") != DESIGN_SHA
        or spec["reference"] != SPEC["base"]
        or spec["parent_protocol_sha256"] != PROTOCOL_SHA
        or probe.sha(HERE / "protocol.json") != PROTOCOL_SHA
        or spec["parent_builds_sha256"] != BUILDS_SHA
        or probe.sha(HERE / "builds.json") != BUILDS_SHA
    ):
        raise ValueError("barrier or inherited study inputs changed")
    return spec


def with_barrier(source):
    # The lifetime WaitGroup continues to own worker shutdown. The new group
    # joins one kernel. Add finishes before the first job is sent on its channel.
    for before, after in [
        (b"completed chan struct{}", b"completed sync.WaitGroup"),
        (b"\t\te.completed = make(chan struct{}, workers)\n", b""),
        (b"e.completed <- struct{}{}", b"e.completed.Done()"),
        (
            b"for w := 0; w < workers; w++ {\n\t\te.jobs <-",
            b"e.completed.Add(workers)\n\tfor w := 0; w < workers; w++ {\n\t\te.jobs <-",
        ),
        (b"for w := 0; w < workers; w++ {\n\t\t<-e.completed\n\t}", b"e.completed.Wait()"),
    ]:
        source = replace_once(source, before, after)
    return source


def build(fixture, out, go):
    spec = design()
    original = json.loads((HERE / "builds.json").read_bytes())["A"]
    files = {key: (fixture / key).read_bytes() for key in original["sources"]}
    if probe.digests(files) != original["sources"]:
        raise ValueError("supply the pinned reference fixture")
    env = probe.isolated_go_environment()
    if probe.command(go, "version", env=env) != SPEC["go"]:
        raise ValueError("unexpected compiler")
    manifest = {}
    for arm in "AB":
        work = out / arm
        (work / probe.PACKAGE).mkdir(parents=True, exist_ok=False)
        inputs = files.copy()
        if arm == "B":
            source = "cmd/monolith/monolith.go"
            inputs[source] = with_barrier(inputs[source])
        for name, data in inputs.items():
            (work / name).write_bytes(data)
        binary = work / "resident.test"
        subprocess.run(
            [go, "test", "-c", "-trimpath", "-buildvcs=false", "-o", binary, "./cmd/monolith"],
            cwd=work, env=env, check=True,
        )
        manifest[arm] = dict(base=spec["reference"], sources=probe.digests(inputs), binary=probe.sha(binary))
    if manifest["A"]["binary"] != original["binary"]:
        raise ValueError("release reference binary differs")
    (out / "builds.json").write_text(json.dumps(manifest, indent=2) + "\n")


def one(model, path):
    spec = design()
    return score(
        model, path, archive=ARCHIVE, protocol_sha=DESIGN_SHA, builds_sha=BINARIES_SHA,
        candidate_executor_bytes=spec["candidate_executor_bytes"],
    )


def collect(models, builds, out):
    spec = design()
    if probe.sha(ARCHIVE / "builds.json") != BINARIES_SHA:
        raise ValueError("barrier binaries changed")
    for model in (spec["first_model"], *spec["conditional_controls"]):
        snapshot = models[model]
        case = out / model
        run(
            model, snapshot, builds, case, False, archive=ARCHIVE,
            candidate_executor_bytes=spec["candidate_executor_bytes"],
        )
        if model == spec["first_model"] and not one(model, case / "events.jsonl")["passed"]:
            break


def journal_path(directory, model):
    flat = directory / (model + ".jsonl")
    live = directory / model / "events.jsonl"
    if flat.exists():
        if live.exists() and probe.sha(flat) != probe.sha(live):
            raise ValueError(f"conflicting {model} journals")
        return flat
    return live


def replay(directory):
    spec = design()
    first = spec["first_model"]
    models = {first: one(first, journal_path(directory, first))}
    for model in spec["conditional_controls"]:
        path = journal_path(directory, model)
        if models[first]["passed"]:
            models[model] = one(model, path)
        elif path.exists():
            raise ValueError("unexpected timing after the frozen stop condition")
    return dict(screen_passed=all(v["passed"] for v in models.values()), models=models)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    b = sub.add_parser("build")
    b.add_argument("fixture", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--go", default="go")
    r = sub.add_parser("run")
    for name in ("llama", "qwen", "gpt", "builds", "out"):
        r.add_argument(name, type=Path)
    s = sub.add_parser("score")
    s.add_argument("--directory", type=Path, default=ARCHIVE)
    a = cli.parse_args()
    if a.action == "build":
        build(a.fixture.resolve(), a.out.resolve(), a.go)
    elif a.action == "run":
        models = {"llama32-3b": a.llama, "qwen25": a.qwen, "gpt2": a.gpt}
        collect(models, a.builds.resolve(), a.out.resolve())
    else:
        print(json.dumps(replay(a.directory), indent=2, allow_nan=False))
