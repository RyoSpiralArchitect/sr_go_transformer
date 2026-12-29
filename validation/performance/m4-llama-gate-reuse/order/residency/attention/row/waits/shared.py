# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0


"""Compile both complete forward methods against one immutable checkpoint."""

import hashlib
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import export, stage
from order.panel import load, probe, require

DIAGNOSTIC_ARMS = "ZN"
METHODS = (
    "prefillSelected",
    "projectQwenQKV",
    "projectQwenQKVRange",
    "projectGroupedGateUp",
    "projectGroupedGateUpRange",
)
CALLER = """func (r *trialResident) decode(t *testing.T) trialSample {
    return r.decodeArm(t,"N")
}

// Only the test switches between implementations. A method value holds
// its workspace receiver, so each policy must recover its own callbacks.
func (r *trialResident) swapProjectionCallbacks() {
    r.work.qkvFn, r.otherQKV = r.otherQKV, r.work.qkvFn
    r.work.gateUpFn, r.otherGate = r.otherGate, r.work.gateUpFn
}

func (r *trialResident) decodeArm(t *testing.T, arm string) trialSample {
    forward := (*Model).prefillSelected
    switch arm {
    case "N":
    case "Z":
        forward = (*Model).prefillSelectedZ
        r.swapProjectionCallbacks()
        defer r.swapProjectionCallbacks()
    default:
        t.Fatal("unknown comparison")
    }
"""


def plan():
    return probe.sha(HERE / "one.md")


def checksums(text):
    return hashlib.sha256(text.encode()).hexdigest()


def reference(z):
    header = """// Copyright 2026 RyoSpiralArchitect
// SPDX-License-Identifier: Apache-2.0
package main
import (
    "context"
    "errors"
    "math"
    "runtime"
    "runtime/trace"
)
"""
    bodies = []
    rename = re.compile(r"\b(" + "|".join(METHODS) + r")\b")
    for name in METHODS:
        matches = re.findall(r"^func \(\w+ \*\w+\) " + name + r"\(.*?^\}", z, re.M | re.S)
        require(len(matches) == 1, "missing reference method")
        body = rename.sub(r"\1Z", matches[0])
        require(re.sub(r"\b(" + "|".join(METHODS) + r")Z\b", r"\1", body) == matches[0], "method drift")
        bodies.append(body)
    return stage.export.formatted(header + "\n\n".join(bodies))


def harness(text, stamped):
    code = stage.fixture(text, "X" if stamped else "Y")
    # fixedState.load starts a fresh workspace for every parent. Keep the
    # control's two saved method values on exactly the same lifetime.
    reset = "endpoint := state.load(t, &r, req)"
    code = stage.rep(code, reset, reset + "\nr.otherQKV, r.otherGate = nil, nil")
    start = code.index("switch req.Arm {")
    end = code.index("reply(r.decode(t))", start) + len("reply(r.decode(t))")
    code = code[:start] + "reply(r.decodeArm(t,req.Arm))" + code[end:]
    key = "type trialResident struct {"
    code = stage.rep(code, key, key + "\notherQKV, otherGate func(int,int)\n")
    code = stage.rep(code, "func (r *trialResident) decode(t *testing.T) trialSample {", CALLER)
    code = stage.rep(
        code,
        "r.m.prefillBorrowed(context.Background(), caches, chunks, r.e, &r.work)",
        "forward(r.m, context.Background(),caches,chunks,r.e,&r.work,nil)",
    )
    return stage.export.formatted(code)


def instrument(src, stamped, *, before_clocks=None):
    diag = stage.stage(src, "N")
    main = src / stage.specialize.MAIN
    p = main.parent / "fixed_resident_test.go"
    control = p.with_name("fixed_reference_test.go")
    checked = load(HERE, "verified-compact.json")
    z = export.standalone("Z")[stage.specialize.MAIN]
    require(checksums(z) == checked["Z"]["runtime"] == diag["reference"], "Z control drift")
    require(probe.sha(main) == checked["N"]["runtime"] == diag["runtime"], "N runtime drift")
    require(not control.exists(), "duplicate control")
    control.write_text(reference(z))
    p.write_text(harness(p.read_text(), stamped))
    if before_clocks is not None:
        before_clocks(main)
    if stamped:
        key = "\tfor w := 0; w < workers; w++ {\n" + stage.SEND
        text = stage.rep(main.read_text(), key, "// Publish the full count of jobs to the journal.\n" + key)
        main.write_text(stage.export.formatted(stage.clocks(text, channel_only=True)))
    require(("dispatchStamp" in main.read_text()) == stamped, "wrong clocks")
    return dict(
        control=diag["reference"],
        runtime=diag["runtime"],
        compiled=probe.sha(main),
        cpu=diag["cpu"],
        storage="heap",
        protocol=plan(),
        stamped=stamped,
    )


def build(folder):
    for name in ("shared", "clocks"):
        require(not (folder / name).exists() and not (folder / (name + ".json")).exists(), "existing binary")
        stage.build(
            stage.pair.b.trial.REV, folder, name, instrument=lambda root: instrument(root, name == "clocks")
        )


def manifest(folder, key):
    require(key in ("shared", "clocks"), "unknown mode")
    info = load(folder, key + ".json")
    old = load(HERE / "admission", "N.json")
    diag = info["diagnostic"]
    hashes = load(HERE, "verified-compact.json")
    require(all(old[k] == info[k] for k in ("revision", "go", "sources", "fixture_sha256")), "different base")
    require(
        diag["control"] == hashes["Z"]["runtime"]
        and diag["runtime"] == hashes["N"]["runtime"]
        and diag["storage"] == "heap"
        and diag["protocol"] == plan()
        and diag["cpu"] == old["diagnostic"]["cpu"]
        and diag["stamped"] == (key == "clocks")
        and (diag["compiled"] == diag["runtime"]) == (key == "shared"),
        "comparison drift",
    )
    files = info["fixture_files"]
    require(
        set(files) == set(old["fixture_files"]) | {"fixed_reference_test.go"}
        and all(files[k] == d for k, d in old["fixture_files"].items() if k != "fixed_resident_test.go"),
        "fixture drift",
    )
    return info


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    build(root)
    for k in ("shared", "clocks"):
        print(k, manifest(root, k)["binary_sha256"])
