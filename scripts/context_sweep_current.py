# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Extend the pinned context-sweep overlay for current grouped projections."""
from pathlib import Path
from tempfile import TemporaryDirectory

from context_sweep_timing import instrument_context_sweep as instrument_legacy

QKV_GROUP = '\t\tif groupQwenProjections && b.QNorm == nil'
COMPACT_QKV = '\t\tif compactAttentionBatch && fourOutputAttentionWeight(b.Q, d)'
GATE_UP_GROUP = '\t\t\tw.projectQwenGateUp(executor, &m.Blocks[l])'


def split_grouped_qkv(text):
    start = text.index(QKV_GROUP)
    fallback = '\t\t} else ' + COMPACT_QKV.lstrip()
    end = text.index(fallback, start)
    prefix = text[start:end + len(fallback)]
    if prefix.count('w.projectQwenQKV(executor, &m.Blocks[l])') != 1:
        raise ValueError('context sweep expected one grouped QKV call')
    return prefix, text[:start] + COMPACT_QKV + text[end + len(fallback):]


def instrument_context_sweep(runtime, compare_shared_kv=False):
    original = runtime.read_text()
    if QKV_GROUP not in original:
        instrument_legacy(runtime, compare_shared_kv)
        return

    prefix, legacy = split_grouped_qkv(original)
    with TemporaryDirectory() as temporary:
        staged = Path(temporary) / runtime.name
        staged.write_text(legacy)
        instrument_legacy(staged, compare_shared_kv)
        measured = staged.read_text()
    if measured.count(COMPACT_QKV) != 1 or measured.count(GATE_UP_GROUP) != 1:
        raise ValueError('context sweep expected one grouped QKV and Gate/Up route')
    timed_gate_up = '\n'.join((
        '\t\t\tvar projectionStartGateUp time.Time',
        '\t\t\tif timing != nil { projectionStartGateUp = time.Now() }',
        GATE_UP_GROUP,
        '\t\t\tif timing != nil {',
        '\t\t\t\ttiming.LayerProjections.Elapsed += time.Since(projectionStartGateUp)',
        '\t\t\t\ttiming.LayerProjections.Calls += 2',
        '\t\t\t}',
    ))
    if "if useMixedQ8Head(" in measured:
        args = "executor, w.Logits[:c.Vocab], w.N[:d], head, heads"
        site = f"q8MixedHead({args})"
        if measured.count(site) != 1:
            raise ValueError("context sweep expected one mixed head call")
        measured = measured.replace(site, f"contextSweepTimedProjection(timing, true, q8MixedHead, {args})")
    runtime.write_text(measured.replace(COMPACT_QKV, prefix).replace(GATE_UP_GROUP, timed_gate_up))
