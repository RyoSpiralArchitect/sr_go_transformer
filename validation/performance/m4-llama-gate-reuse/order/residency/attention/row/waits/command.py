# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Apply the chosen clean patch, build the CLI and check the complete output."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import export, headroom, reference as ref, stream, verify
from order.residency.attention.row import parity
from order.panel import load, probe, require


def runtime_for(arm):
    if arm == "A":
        return load(HERE.parent / "values", "sources.json")[verify.MAIN]
    if arm == "N":
        return load(HERE, "verified-compact.json")[arm]["runtime"]
    if arm == "S":
        return load(HERE / "confirm", arm + ".json")["diagnostic"]["runtime"]
    return load(HERE / "direct", arm + ".json")["diagnostic"]["runtime"]


def arm_for(arm):
    if arm == "A":
        require(stream.report.sha(runtime_for(arm)), "unverified native command")
    elif arm == "N":
        require(arm in load(HERE, "verified-compact.json"), "unverified compact command")
    elif arm == "S":
        require(load(HERE / "Y", "result.json")["selected"] == arm, "unqualified command")
    else:
        require(arm == stream.policy(2), "unknown command")
    return arm


def package(folder, arm=None):
    arm = arm_for(arm or stream.policy(2))
    src = folder / "src"
    require(not (folder / arm).exists(), "existing binary")
    verify.sources(src, arm)
    manifest = (
        "verified-ladder.json" if arm == "S" else "verified-handoff.json" if arm in "DE" else "verified.json"
    )
    expected = (
        runtime_for(arm)
        if arm == "A"
        else load(HERE, "verified-compact.json" if arm == "N" else manifest)[arm]["runtime"]
    )
    runtime = probe.sha(src / verify.MAIN)
    require(runtime == expected, "unverified code")
    env = probe.isolated_go_environment()
    require(
        env["CGO_ENABLED"] == "0"
        and probe.command("go", "version", env=env) == load(HERE / "J", "J.json")["go"],
        "wrong toolchain",
    )
    subprocess.run(
        ["go", "build", "-trimpath", "-buildvcs=false", "-o", folder / arm, "./cmd/monolith"],
        cwd=src,
        env=env,
        check=True,
    )
    (folder / "policy.patch").write_text(export.patch(arm))
    (folder / "prompt.txt").write_text(stream.prompt())
    build = dict(
        arm=arm,
        base=verify.BASE,
        runtime=runtime,
        binary=probe.sha(folder / arm),
        patch=probe.sha(folder / "policy.patch"),
        config=probe.sha(parity.main.HERE / "config.json"),
        protocol=probe.sha(HERE / "command.md"),
    )
    (folder / "build.json").write_text(json.dumps(build, indent=2) + "\n")
    return build


def generate(folder, model, reference):
    build = load(folder, "build.json")
    arm = arm_for(build["arm"])
    base = reference.read_bytes()
    require(
        build["arm"] == arm
        and build["binary"] == probe.sha(folder / arm)
        and build["protocol"] == probe.sha(HERE / "command.md")
        and build["patch"] == probe.sha(folder / "policy.patch"),
        "command drift",
    )
    require(
        probe.sha(folder / "prompt.txt") == parity.config()["prompt_sha256"]
        and parity.generate.output(base) == parity.main.expected(),
        "wrong prompt or reference",
    )
    dest = folder / "cli"
    initial = ref.preflight(dest, model, ())
    require(initial == headroom.check(dest), "command preflight")
    log = ref.Recorder(dest / "journal.jsonl", initial)
    with log.log:
        log.save("before", initial=initial, build=build)
        status = parity.generate.invoke(dest, model, arm, log.save, probe.isolated_go_environment())
        log.save("exit", **status)
        require(status["exit"] == 0, "CLI exit")
        data = (dest / (arm + ".output")).read_bytes()
        first = json.loads(data)["token_ids"][:8]
        key = hashlib.sha256(json.dumps(first, separators=(",", ":")).encode()).hexdigest()
        log.save("completion", arm=arm, equal=data == base, first=key, **parity.generate.output(data))
        require(data == base, "main CLI mismatch")
        log.save("after")
    return score(dest)


def score(folder):
    rows = list(map(json.loads, (folder / "journal.jsonl").read_text().splitlines()))
    journal = ref.pair.parent.GuardedJournal(rows)
    require(headroom.check(folder) == journal.initial and len(rows) >= 4, "command preflight")
    build = rows[0]["build"]
    arm = arm_for(build["arm"])
    require(
        build["arm"] == arm
        and build["base"] == verify.BASE
        and build["protocol"] == probe.sha(HERE / "command.md")
        and build["config"] == probe.sha(parity.main.HERE / "config.json")
        and build["runtime"] == runtime_for(arm)
        and all(stream.report.sha(build[k]) for k in ("binary", "patch")),
        "wrong build",
    )
    for _ in range(len(rows) - 4):
        journal.take("running", arm=arm)
    status = journal.take("exit", exit=0)
    require(status["peak_rss_bytes"] > 0, "missing RSS")
    sig = parity.main.expected()
    first = load(HERE / "live", "result.json")["signatures"]["A"][0]
    journal.take("completion", arm=arm, equal=True, first=first, **sig)
    journal.take("after")
    return dict(
        build=build,
        signature=sig,
        first=first,
        peak_rss_bytes=status["peak_rss_bytes"],
        environment=journal.finish(),
        files={key: probe.sha(folder / key) for key in ("settle.jsonl", "journal.jsonl")},
    )


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "build":
        result = package(Path(sys.argv[2]).resolve(), *sys.argv[3:])
    else:
        paths = [Path(v).resolve() for v in sys.argv[2:]]
        result = {"generate": generate, "score": score}[action](*paths)
    print(json.dumps(result, indent=2))
