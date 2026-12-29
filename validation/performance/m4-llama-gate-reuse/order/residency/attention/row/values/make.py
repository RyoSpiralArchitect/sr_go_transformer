# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Generate the standalone A patch and the offline three-way replay executable."""

import difflib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import shared, stage, verify
from order.panel import load, probe, require

MAIN = stage.specialize.MAIN
EXTRA = ("attention_three_darwin_arm64.go", "attention_three_darwin_arm64.s", "attention_three_test.go")
SWITCH = "ZNAANZ"


def plan():
    return probe.sha(HERE / "protocol.md")


def runtime(n):
    require(shared.checksums(n) == load(shared.HERE, "verified-compact.json")["N"]["runtime"], "N drift")
    # Keep a reviewable N-to-A diff. Restore the context markers omitted
    # from blank and tab-indented lines in the checked-in template.
    template = (HERE / "three.patch.txt").read_text().splitlines(True)
    lines = [" " + v if v.startswith(("\n", "\t")) else v for v in template]
    src = n.splitlines(True)
    out = []
    pos = 0
    for line in lines[2:]:
        if line.startswith("@@"):
            first = int(line.split()[1][1:].split(",")[0]) - 1
            require(first >= pos, "overlapping hunks")
            out.extend(src[pos:first])
            pos = first
        else:
            require(line[0] in " +-", "bad diff")
            if line[0] != "+":
                require(src[pos] == line[1:], "context drift")
                pos += 1
            if line[0] != "-":
                out.append(line[1:])
    out.extend(src[pos:])
    require(
        list(difflib.unified_diff(src, out, fromfile="a/" + MAIN, tofile="b/" + MAIN)) == lines,
        "regenerated diff differs",
    )
    return "".join(out)


def standalone():
    files = shared.export.standalone("N")
    files[MAIN] = runtime(files[MAIN])
    for name in EXTRA:
        files["cmd/monolith/" + name] = (HERE / (name + ".txt")).read_text()
    return files


def verified_export():
    # The Go entry point alone does not identify the native implementation.
    # Check every added or changed source before emitting an ordinary patch.
    files = standalone()
    actual = {name: shared.checksums(content) for name, content in files.items()}
    require(actual == load(HERE, "sources.json"), "standalone source drift")
    return files


def compact_control(n):
    # N and A have identical projections. Share their callback slots and
    # helpers. Only A enables the new field on the local attention plan.
    matches = re.findall(r"^func \(m \*Model\) prefillSelected\(.*?^\}", n, re.M | re.S)
    require(len(matches) == 1, "N method")
    before = "func (m *Model) prefillSelected("
    return stage.rep(matches[0], before, before.replace("Selected", "SelectedN"))


def install(main):
    n = main.read_text()
    main.write_text(runtime(n))
    sources = {}
    for name in EXTRA[:2]:
        path = main.with_name(name)
        require(not path.exists(), "existing kernel")
        path.write_bytes((HERE / (name + ".txt")).read_bytes())
        sources[name] = probe.sha(path)
    return n, sources


def witness():
    check = (shared.HERE / "switch.go.txt").read_text()
    check = stage.rep(check, "ZNNZ", SWITCH)
    key = "m, _ := shapeModel()"
    check = stage.rep(
        check,
        key,
        """
    native := attentionThreeValuePage
    if native == nil { t.Fatal("no page kernel") }
    var calls atomic.Int64
    defer func(){ attentionThreeValuePage = native }()
    attentionThreeValuePage = func(v *uint16, stride, n int, o, a, b, c *float32) {
        calls.Add(1)
        native(v,stride,n,o,a,b,c)
    }
    """
        + key,
    )
    check = stage.rep(
        check,
        "// CHECK_WAVES",
        """
        var expected int64
        if arm == "A" && rows == 2 { expected = 7*28*2*8*33 }
        if got := calls.Swap(0); got != expected {
            t.Fatal("wrong number of native pages", arm, rows, got, expected)
        }
    """,
    )
    fixture = stage.rep(verify.bounds.fixture(), "import (", 'import (\n"sync/atomic"')
    return stage.export.formatted(fixture + check)


def instrument(src, *, stamped=False):
    info = shared.instrument(src, stamped, before_clocks=install)
    main = src / MAIN
    n = shared.export.standalone("N")[MAIN]
    require(shared.checksums(n) == info["runtime"], "reference drift")
    sources = {name: probe.sha(main.with_name(name)) for name in EXTRA[:2]}
    control = main.with_name("fixed_reference_test.go")
    control.write_text(stage.export.formatted(control.read_text() + "\n" + compact_control(n)))
    resident = main.with_name("fixed_resident_test.go")
    text = stage.rep(
        resident.read_text(),
        'case "N":\n\tcase "Z":',
        """case "A":
        if attentionThreeValuePage == nil { t.Fatal("missing native page kernel") }
    case "N":
        forward = (*Model).prefillSelectedN
    case "Z":""",
    )
    resident.write_text(stage.export.formatted(text))
    # This counter wrapper exists only during TestResidentSwitch.
    main.with_name("fixed_pages_test.go").write_text(witness())
    info.update(compiled=probe.sha(main), kernel=sources, protocol=plan())
    return info


def manifest(folder):
    record = load(folder, "three.json")
    original = shared.manifest(shared.HERE / "one" / "ZN", "shared")
    require(
        all(original[k] == record[k] for k in ("revision", "go", "sources", "fixture_sha256")),
        "different baseline",
    )
    d = dict(original["diagnostic"])
    d.update(
        compiled=load(HERE, "sources.json")[MAIN],
        kernel={n: probe.sha(HERE / (n + ".txt")) for n in EXTRA[:2]},
        protocol=plan(),
    )
    require(d == record["diagnostic"], "source drift")
    require(
        set(record["fixture_files"]) == set(original["fixture_files"]) | {"fixed_pages_test.go"}
        and record["fixture_files"]["fixed_comparison_test.go"]
        == original["fixture_files"]["fixed_comparison_test.go"],
        "fixture drift",
    )
    return record


def check(folder):
    info = manifest(folder)
    require(probe.sha(folder / "three") == info["binary_sha256"], "binary drift")
    result = subprocess.run(
        [str(folder / "three"), "-test.run=^TestResidentSwitch$", "-test.v"],
        capture_output=True,
        text=True,
        timeout=360,
    )
    require(result.returncode == 0, (result.stdout + result.stderr)[-1600:])
    lines = [line.split()[1:] for line in result.stdout.splitlines() if line.startswith("switch ")]
    old = load(shared.HERE, "switch.json")
    require(lines == old["cells"], "synthetic drift")
    return dict(
        old,
        order=SWITCH,
        dual_native_calls_per_replay={"A": 7 * 28 * 2 * 8 * 33, "Z": 0, "N": 0},
        single_native_calls_per_replay=0,
        binary=info["binary_sha256"],
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["patch"]:
        sys.stdout.write(shared.export.patch("A"))
    elif sys.argv[1:] == ["sources"]:
        print(json.dumps({k: shared.checksums(v) for k, v in standalone().items()}, indent=2))
    else:
        directory = Path(sys.argv[1]).resolve()
        require(not any((directory / f).exists() for f in ("three", "three.json")), "existing binary")
        stage.build(stage.pair.b.trial.REV, directory, "three", instrument=instrument)
        print(json.dumps(check(directory), indent=2))
