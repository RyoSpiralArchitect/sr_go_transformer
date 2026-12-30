# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage the same four policies with or without per-job clocks."""

from pathlib import Path
import hashlib
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row import pair, export, specialize
from order.panel import load, probe, require
from resident import build

ARMS = "ZWPC"
NEXT = "ZPDE"
LADDER = "ZQPS"
SELECTORS = ("G", "T", "J", "U", "X", "Y")
PROBES = ("G", "U", "X")
TRACES = {"R": "T", "V": "J", "K": "Y"}


def arms(mode):
    if mode in ("X", "Y", "K"):
        return LADDER
    return NEXT if mode in ("J", "U", "V") else ARMS


def design(mode):
    if mode == "N":
        return probe.sha(HERE / "compact.md")
    if mode == "K":
        return probe.sha(HERE / "trace-y.md")
    if mode in ("X", "Y", "Q", "S"):
        return probe.sha(HERE / "ladder.md")
    return probe.sha(HERE / ("handoff.md" if mode in ("J", "U", "D", "E", "V") else "protocol.md"))


rep = pair.b.replace
PRE = "\tupElements := n * c.Hidden"
FIELDS = "type kernelExecutor struct {\n"
SEND = "\t\te.jobs <- kernelJob{lo: n * w / workers, hi: n * (w + 1) / workers, fn: fn}"
RECEIVE = "\tfor w := 0; w < workers; w++ {\n\t\t<-e.completed\n\t}"
ELIGIBLE = """eligibleDual := compactAttentionBatch && q4AutoProjections &&
    c.Heads == 24 && c.KVHeads == 8 && c.Layers == 28 && c.Vocab == 128256 &&
    minPos >= 1024 && maxPos < 2048 && caches[0].format == "f16" && caches[1].format == "f16"
"""


def wait(code, select):
    code = rep(code, FIELDS, FIELDS + "dualWait bool\ncompletion sync.WaitGroup\n")
    condition = "eligibleDual && executor.waitOption" if select else "eligibleDual"
    code = rep(
        code,
        PRE,
        """// One owner. No request may change policy until every task has completed.
    if """
        + condition
        + """ {
        executor.dualWait = true
        defer func() { executor.dualWait = false }()
    }
"""
        + PRE,
    )
    code = rep(
        code,
        "\t\te.completed <- struct{}{}",
        """if e.dualWait {
        e.completion.Done()
    } else {
        e.completed <- struct{}{}
    }""",
    )
    send_loop = "\tfor w := 0; w < workers; w++ {\n" + SEND
    code = rep(
        code,
        send_loop,
        """// Publish the full count before a fast worker can finish its first job.
    if e.dualWait {
        e.completion.Add(workers)
    }
"""
        + send_loop,
    )
    return rep(
        code,
        RECEIVE,
        """if e.dualWait {
        e.completion.Wait()
    } else {
"""
        + RECEIVE
        + "\n}",
    )


def compact_callbacks(code, projection):
    """Keep Z's executor and job types byte-for-byte unchanged."""
    code = code.replace("projectQwenQKVRange", "projectGroupedQKVRange")
    # Use S's exact tile loops, with no switch on the executor's linear kernel.
    qkv = projection[projection.index("q := fp32Kernel") : projection.index("\n\t\treturn")]
    gate = projection[projection.index("gate := fp32Kernel") : projection.index("\n}\n\nfunc dualGateUpOK")]
    for kind, width, body in (("QKV", "Q", qkv), ("GateUp", "Gate", gate)):
        point = (
            f"func (w *decodeWorkspace) projectGrouped{kind}Range(lo, hi int) {{\n\tb := w.projectionBlock"
        )
        branch = f"\nif len(w.N) == 2*b.{width}.Cols {{\n{body}\nreturn\n}}"
        code = rep(code, point, point + branch)
    code = rep(
        code,
        "// The activation may overwrite Gate only after the projections have joined.",
        "// The one-row path activates on the owner after both projections join.",
    )
    code = rep(
        code,
        "// Gate values are dead after activation. Overwrite them only after\n"
        "\t\t// the projections join, preserving each element's arithmetic order.",
        "// In the paired path each lane activates its own finished tiles.\n"
        "\t\t// All other paths overwrite Gate on the owner after the join.",
    )
    methods = (HERE / "compact.go.txt").read_text() + projection[projection.index("\nfunc dualGateUpOK") :]
    point = "func qwenShortQ4Weight("
    return rep(code, point, methods + "\n" + point)


def group(code, select, qkv_only=False, compact=False):
    code = rep(
        code, PRE, "groupDual := eligibleDual" + (" && executor.groupOption" if select else "") + "\n" + PRE
    )
    projection = (HERE / "projections.go.txt").read_text()
    if compact:
        code = compact_callbacks(code, projection)
    else:
        code = rep(code, FIELDS, FIELDS + "dualProjection *decodeWorkspace\n")
        code = rep(code, "func qwenShortQ4Weight(", projection + "\nfunc qwenShortQ4Weight(")
        entry = "e.linearFn = func(lo, hi int) {"
        code = rep(
            code,
            entry,
            entry
            + """
            if w := e.dualProjection; w != nil {
                w.projectDualRange(e.linear.w, lo, hi)
                return
            }""",
        )
    old = "\n".join(f"\t\t\t\tlinearQ4FourInto(executor, w.{v}, input, b.{v}, n)" for v in "QKV")
    code = rep(
        code,
        old,
        """if groupDual && b.QNorm == nil && b.QB == nil && b.KB == nil && b.VB == nil {
        w.projectDual(executor, &m.Blocks[l], true)
    } else {
"""
        + old
        + "\n}",
    )
    if qkv_only:
        return code
    code = rep(
        code,
        "if groupGateUp {",
        """dualGate := groupDual && b.QNorm == nil && dualGateUpOK(&b, input)
    if dualGate {
        w.projectDual(executor, &m.Blocks[l], false)
    } else if groupGateUp {""",
    )
    return rep(code, "if !groupGateUp {", "if !groupGateUp && !dualGate {")


def clocks(code, *, channel_only=False):
    code = rep(
        code, FIELDS, (HERE / "clock.go.txt").read_text() + "\n" + FIELDS + "journal *dispatchJournal\n"
    )
    code = rep(code, "type kernelJob struct {", "type kernelJob struct {\nstamp *dispatchStamp")
    code = rep(code, "\t\t\tgo e.run()", "\t\t\tgo e.run(i)")
    code = rep(code, "func (e *kernelExecutor) run()", "func (e *kernelExecutor) run(worker int)")
    code = rep(
        code,
        "\t\tjob.fn(job.lo, job.hi)",
        """job.stamp.worker = worker
        job.stamp.entry = time.Now()
        job.fn(job.lo, job.hi)
        job.stamp.exit = time.Now()""",
    )
    start = "// Publish the full count"
    code = rep(
        code,
        start,
        """if workers != 4 { panic("expected four jobs") }
    wave := &e.journal.dispatch[e.journal.count]
    e.journal.count++
    wave.n, wave.work = n, work
    wave.begin = time.Now()
    """
        + start,
    )
    code = rep(
        code,
        SEND + "\n\t}",
        "wave.send[w] = time.Now()\n" + SEND[:-1] + ", stamp: &wave.job[w]}\n}\nwave.sent = time.Now()",
    )
    if channel_only:
        return rep(code, RECEIVE, RECEIVE + "\nwave.joined = time.Now()")
    return rep(code, RECEIVE + "\n}", RECEIVE + "\n}\nwave.joined = time.Now()")


def handoff(code, select):
    if select:
        code = rep(code, FIELDS, FIELDS + "handoffOption bool\n")
    code = rep(
        code, "func qwenShortQ4Weight(", (HERE / "handoff.go.txt").read_text() + "\nfunc qwenShortQ4Weight("
    )
    code = rep(code, "4, 2*rows*3072)", "4, 2*rows*3072+w.attention.plan.work)")
    tail = "q4FFNFourRange(&v, 8*lo, 8*hi)"
    code = rep(
        code,
        tail,
        tail
        + """
        if w.attention.rows == 2 {
            for lane:=lo; lane<hi; lane++ {
                w.attendPairLane(lane)
            }
        }""",
    )
    k = code.index("if groupLlamaGateUp && attention.sharedKV")
    pos = code.index("} else {", k)
    guard = "groupDual && executor.handoffOption" if select else "groupDual"
    return (
        code[:pos]
        + """} else if """
        + guard
        + """ && attention.sharedKV && attention.lanes == 4 &&
              b.QNorm == nil && b.QB == nil && b.KB == nil && b.VB == nil &&
              fourOutputAttentionWeight(b.Q,d) && fourOutputAttentionWeight(b.K,kd) &&
              fourOutputAttentionWeight(b.V,kd) && quantizedNarrowInputsFit(input) {
        if err:=w.projectAndAttendPair(executor,&m.Blocks[l],l,attention); err!=nil {
            region.End()
            return nil,err
        }
    """
        + code[pos:]
    )


def activation(code, select):
    # P and S share the same tiling and Up writeback. A direct S binary
    # needs no selector in either the owner or worker.
    code = rep(
        code, "func qwenShortQ4Weight(", (HERE / "activate.go.txt").read_text() + "\nfunc qwenShortQ4Weight("
    )
    if select:
        code = rep(code, FIELDS, FIELDS + "gateOption, activateOption bool\n")
        code = rep(code, "dualGate := groupDual &&", "dualGate := groupDual && executor.gateOption &&")
        code = rep(
            code,
            "w.projectDualRange(e.linear.w, lo, hi)",
            "w.projectDualRange(e.linear.w, lo, hi, e.activateOption)",
        )
        code = rep(
            code,
            "projectDualRange(first *Param, lo, hi int)",
            "projectDualRange(first *Param, lo, hi int, activate bool)",
        )
    end = "q4FFNFourRange(&up, 64*lo, 64*hi)"
    action = "w.activateDualRange(lo, hi)"
    code = rep(code, end, end + "\n" + ("if activate {" + action + "}" if select else action))
    owner = """for i, v := range w.G {
				w.G[i] = float32(float64(v)/(1+math.Exp(-float64(v)))) * w.U[i]
			}"""
    guard = "!dualGate || !executor.activateOption" if select else "!dualGate"
    return rep(code, owner, "if " + guard + " {\n" + owner + "\n}")


def runtime(code, mode):
    """Direct policies have no selector. Only PROBES time the job loop."""
    select = mode in SELECTORS
    require(select or mode in tuple(ARMS + NEXT + LADDER + "N"), "bad mode")
    if mode == "Z":
        return code
    code = rep(code, PRE, ELIGIBLE + PRE)
    if select:
        code = rep(code, FIELDS, FIELDS + "waitOption, groupOption bool\n")
    if select or mode in ("W", "C", "E"):
        code = wait(code, select)
    if select or mode in ("P", "C", "D", "E", "Q", "S", "N"):
        code = group(code, select, qkv_only=mode == "Q", compact=mode == "N")
    if mode in ("X", "Y", "S", "N"):
        code = activation(code, select)
    if mode in ("J", "U", "D", "E"):
        code = handoff(code, select)
    if mode in PROBES:
        code = clocks(code)
    return export.formatted(code)


def fixture(code, mode):
    code = rep(code, "\tdefer mapResident(t, m)()\n", "")
    code = rep(
        code,
        "reply(state.load(t, &r, req))",
        """endpoint := state.load(t, &r, req)
        debug.FreeOSMemory()
        reply(endpoint)""",
    )
    code = rep(code, "type trialRequest struct {", "type trialRequest struct {\nArm string")
    code = rep(
        code,
        "reply(r.decode(t))",
        """switch req.Arm {
        case "Z", "W", "P", "C":
            r.e.waitOption = req.Arm == "W" || req.Arm == "C"
            r.e.groupOption = req.Arm == "P" || req.Arm == "C"
        default:
            t.Fatal("unknown policy")
        }
        reply(r.decode(t))""",
    )
    if mode in ("J", "U"):
        code = rep(
            code,
            '''case "Z", "W", "P", "C":
            r.e.waitOption = req.Arm == "W" || req.Arm == "C"
            r.e.groupOption = req.Arm == "P" || req.Arm == "C"''',
            '''case "Z", "P", "D", "E":
            r.e.waitOption = req.Arm == "E"
            r.e.groupOption = req.Arm != "Z"
            r.e.handoffOption = req.Arm == "D" || req.Arm == "E"''',
        )
    if mode in ("X", "Y"):
        code = rep(
            code,
            '''case "Z", "W", "P", "C":
            r.e.waitOption = req.Arm == "W" || req.Arm == "C"
            r.e.groupOption = req.Arm == "P" || req.Arm == "C"''',
            '''case "Z", "Q", "P", "S":
            r.e.groupOption = req.Arm != "Z"
            r.e.gateOption = req.Arm == "P" || req.Arm == "S"
            r.e.activateOption = req.Arm == "S"''',
        )
    if mode in PROBES:
        code = rep(code, "type trialSample struct {", "type trialSample struct {\nWaves [7][][20]int64")
        code = rep(
            code,
            "var sample trialSample",
            """var sample trialSample
            r.e.journal = new(dispatchJournal)
            defer func() { r.e.journal = nil }()""",
        )
        code = rep(
            code, "runtime.ReadMemStats(&before)", "r.e.journal.count = 0\nruntime.ReadMemStats(&before)"
        )
        code = rep(
            code,
            "runtime.ReadMemStats(&after)",
            "runtime.ReadMemStats(&after)\nsample.Waves[step] = r.e.journal.rows()",
        )
    if mode == "X":
        code = rep(code, "type trialSample struct {", "type trialSample struct {\nGaps [7][]int64")
        point = "sample.Waves[step] = r.e.journal.rows()"
        code = rep(
            code,
            point,
            point
            + """
        // All timestamps are read from the same existing journal after timing.
        sample.Gaps[step] = make([]int64, r.e.journal.count)
        for i:=1; i<r.e.journal.count; i++ {
            pairs:=r.e.journal.dispatch[i-1:i+1]
            sample.Gaps[step][i]=pairs[1].begin.Sub(pairs[0].joined).Nanoseconds()
        }""",
        )
    return export.formatted(code)


def stage(src, mode):
    previous = pair.stage_static(src)
    require(previous == pair.manifests("Z")["Z"]["diagnostic"], "Z drift")
    main = src / specialize.MAIN
    harness = main.parent / "fixed_resident_test.go"
    main.write_text(runtime(main.read_text(), mode))
    if mode in SELECTORS:
        harness.write_text(fixture(harness.read_text(), mode))
    require(("dispatchStamp" in main.read_text()) == (mode in PROBES), "clock contamination")
    return dict(
        reference=previous["runtime"],
        runtime=probe.sha(main),
        cpu=previous["cpu"],
        storage="heap" if mode in SELECTORS else "mapped",
        policy=mode,
        protocol=design(mode),
    )


def compile_mode(folder, mode):
    require(not (folder / mode).exists() and not (folder / f"{mode}.json").exists(), "existing build")
    build(pair.b.trial.REV, folder, mode, instrument=lambda src: stage(src, mode))
    # The experiment fixture and CLI must exercise the same Go source.
    manifest = load(folder, mode + ".json")
    direct = runtime(specialize.standalone("Z")[specialize.MAIN], mode)
    require(
        hashlib.sha256(direct.encode()).hexdigest() == manifest["diagnostic"]["runtime"], "runtime mismatch"
    )


if __name__ == "__main__":
    for key in sys.argv[2:]:
        compile_mode(Path(sys.argv[1]).resolve(), key)
