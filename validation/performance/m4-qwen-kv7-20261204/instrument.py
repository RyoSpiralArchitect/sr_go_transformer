#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Add attention timing and routing witnesses to a temporary test build."""
from pathlib import Path
import shutil
import sys


def instrument(directory):
    source = directory / "monolith.go"
    text = source.read_text()
    replacements = [
        ("w.attend(executor, c, l, n, attention)", "trialTimedAttend(w, executor, c, l, n, attention)"),
        ("func attendF16(q, out, scores []float32, length int, kv func(int) ([]uint16, []uint16)) float64 {",
         "\n\tif trialWitness != nil { trialWitness[1].Add(1) }"),
    ]
    if "func attentionSevenKVRange(" in text:
        replacements.append((
            "func attendSevenKVBlock[S attentionScoreGroup](q, out []float32, scores S, cache *KVCache, layer, head int) {",
            "\n\tif trialWitness != nil { trialWitness[len(scores)].Add(1) }"))
    for before, after in replacements:
        if text.count(before) != 1:
            raise ValueError(f"unexpected instrumentation site: {before}")
        text = text.replace(before, before + after if after.startswith("\n") else after)
    source.write_text(text)
    shutil.copyfile(Path(__file__).with_name("stage_test.go.txt"), directory / "kv7_stage_test.go")


if __name__ == "__main__":
    instrument(Path(sys.argv[1]))
