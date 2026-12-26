# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check an uninstrumented row CLI against the original main completion."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
from order.residency.attention.row import export, panel
from order.residency.attention.confirm.cli import generate, parity as main, prepare
from order.residency import score as parent
from order.panel import FILES, check, host, probe, load, require


def config():
    ref = load(main.HERE, "config.json")
    require(ref["flags"] == prepare.FLAGS and ref["prompt_tokens"] == 1024, "invocation drift")
    require(main.expected()["completion"] == 64, "main completion")
    return ref


def package(arm, folder, model):
    require(arm in ("R", "B", "D", "Z"), "invalid row arm")
    if arm == "Z":
        from order.residency.attention.row import specialize as builder
    else:
        builder = export
    source = folder / "src"
    require(not source.exists() and not (folder / arm).exists(), "use an empty directory")
    source.mkdir()
    with (folder / "pending.patch").open("x") as f:
        f.write(builder.patch(arm))
    subprocess.run(
        [
            "git",
            "archive",
            "--format=tar",
            "-o",
            folder / "main.tar",
            export.BASE,
            "--",
            "cmd/monolith",
            "go.mod",
            "go.sum",
        ],
        cwd=export.ROOT,
        check=True,
    )
    subprocess.run(["tar", "-xf", folder / "main.tar"], cwd=source, check=True)
    (folder / "main.tar").unlink()
    require(prepare.prior.all_digests(source) == load(main.HERE.parent, "M.json")["sources"], "main drift")
    for option in (["--check"], []):
        subprocess.run(["git", "apply", *option, folder / "pending.patch"], cwd=source, check=True)
    for name, value in builder.standalone(arm).items():
        require((source / name).read_text() == value, "patched source mismatch")
    env = probe.isolated_go_environment()
    require(
        env["CGO_ENABLED"] == "0" and probe.command("go", "version", env=env) == load(HERE, "T.json")["go"],
        "wrong Go toolchain",
    )
    subprocess.run(
        ["go", "build", "-trimpath", "-buildvcs=false", "-o", folder / arm, "./cmd/monolith"],
        env=env,
        cwd=source,
        check=True,
    )
    ref = config()
    require(probe.sha(prepare.prior.CORPUS) == ref["corpus_sha256"], "wrong corpus")
    docs = json.loads(prepare.prior.CORPUS.read_text())["evaluation_documents"]
    words = (" ".join(d["text"] for d in docs) + " ").split() * 8
    prompt = " ".join(words[: ref["words"]]) + " and" * ref["padding"]
    (folder / "prompt.txt").write_text(prompt)
    require(probe.sha(folder / "prompt.txt") == ref["prompt_sha256"], "prompt mismatch")
    ids = prepare.tokens(folder, model, arm, prompt)
    require(
        len(ids) == 1024 and sha256(json.dumps(ids).encode()).hexdigest() == ref["ids_sha256"],
        "tokenization mismatch",
    )
    record = dict(
        arm=arm,
        binary=probe.sha(folder / arm),
        runtime=probe.sha(source / "cmd/monolith/monolith.go"),
        patch=probe.sha(folder / "pending.patch"),
        config=probe.sha(main.HERE / "config.json"),
        protocol=probe.sha(HERE / "parity.md"),
    )
    prepare.prior.save(folder / "build.json", record)
    return record


def run(folder, model, reference):
    env = probe.isolated_go_environment()
    require(probe.command("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") == "Apple M4", "wrong CPU")
    require(all(probe.sha(model / n) == h for n, h in FILES.items()), "model drift")
    base = reference.read_bytes()
    require(generate.output(base) == main.expected(), "wrong main output")
    build = load(folder, "build.json")
    arm = build["arm"]
    require(arm in ("R", "B", "D", "Z") and probe.sha(folder / arm) == build["binary"], "executable drift")
    require(
        probe.sha(folder / "prompt.txt") == config()["prompt_sha256"]
        and probe.sha(main.HERE / "config.json") == build["config"],
        "prompt drift",
    )
    require(probe.sha(HERE / "parity.md") == build["protocol"], "protocol drift")
    out = folder / "cli"
    out.mkdir(mode=0o700)
    initial = main.wait(out)
    start = time.monotonic_ns()
    with (out / "journal.jsonl").open("x", buffering=1) as journal:

        def save(event, **fields):
            row = dict(event=event, offset=time.monotonic_ns() - start, **host(), **fields)
            print(json.dumps(row, separators=(",", ":")), file=journal)
            check(row, initial, generate.collect.settle.AC)
            return row

        before = save("before", initial=initial, build=build)
        require(before["memory"]["free_percent"] >= 50, "lost headroom")
        print("checking direct CLI", arm, flush=True)
        status = generate.invoke(out, model, arm, save, env)
        save("exit", code=status["exit"])
        require(status["exit"] == 0, "CLI exit")
        data = (out / (arm + ".output")).read_bytes()
        save("completion", arm=arm, equal=data == base, **generate.output(data))
        require(data == base, "main output mismatch")
        save("after")
    return verify(out)


def verify(folder):
    initial = panel.stable(folder)
    rows = list(map(json.loads, (folder / "journal.jsonl").read_text().splitlines()))
    reader = parent.GuardedJournal(rows)
    require(reader.initial == initial and rows[0]["memory"]["free_percent"] >= 50, "wrong preflight")
    build = rows[0]["build"]
    arm = build["arm"]
    require(arm in ("R", "B", "D", "Z") and len(rows) > 4, "wrong direct candidate")
    require(
        build["config"] == probe.sha(main.HERE / "config.json")
        and build["protocol"] == probe.sha(HERE / "parity.md"),
        "settings drift",
    )
    for _ in range(len(rows) - 4):
        reader.take("running", arm=arm)
    reader.take("exit", code=0)
    reader.take("completion", arm=arm, equal=True, **main.expected())
    reader.take("after")
    return dict(
        build=build,
        signature=main.expected(),
        environment=reader.finish(),
        files={name: probe.sha(folder / name) for name in ("settle.jsonl", "journal.jsonl")},
    )


if __name__ == "__main__":
    action = sys.argv[1]
    paths = [Path(v).resolve() for v in sys.argv[2:]]
    if action == "build":
        result = package(sys.argv[2], *paths[1:])
    elif action == "run":
        result = run(*paths)
    elif action == "verify":
        result = verify(*paths)
    else:
        raise SystemExit("use build ARM OUT MODEL, run OUT MODEL MAIN_OUTPUT or verify LOGS")
    print(json.dumps(result, indent=2))
