# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Stage and replay a shorter ordinary HTTP comparison on Linux."""
from pathlib import Path
import shutil
import sys


def intel_order(arms, wave, n):
    if n != 64 or arms != ("DP", "PD")[wave]:
        raise ValueError("unexpected Intel schedule")
    for arm in arms:
        yield arm, "warm", -1, "A"
    for i, cohort in enumerate(("AB", "BA")):
        for arm in arms if i == 0 else arms[::-1]:
            yield arm, "matching", i, cohort
        for arm in arms[::-1] if i == 0 else arms:
            yield arm, ("different", "single")[i], i, ("AC", "CA")[wave] if i == 0 else "A"


def prepare(folder):
    # Use a private copy of the previous probe. Linux wait4 returns KiB.
    here = Path(__file__).resolve().parent
    folder.mkdir()
    for name in ("stagger.py", "intel.py"):
        shutil.copyfile(here / name, folder / name)
    code = (here.parent / "m4-llama-gate-ttft/http_probe.py").read_text()
    old = 'env.update(HF_HUB_OFFLINE="1", GOMAXPROCS="4")'
    new = 'env.update(HF_HUB_OFFLINE="1", GOMAXPROCS="4", MONOLITH_Q4_FFN_AVX2="all+attention")'
    if code.count(old) != 1 or code.count("return usage.ru_maxrss") != 1:
        raise ValueError("unexpected server launcher")
    code = code.replace(old, new).replace("return usage.ru_maxrss", "return usage.ru_maxrss * 1024")
    (folder / "http_probe.py").write_text(code)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        prepare(Path(sys.argv[1]))
    else:
        import http_probe
        import stagger

        model, inputs, folder, bins, wave = sys.argv[1:]
        wave = int(wave)
        stagger.schedule = intel_order
        stagger.run(Path(model), Path(inputs), Path(folder), Path(bins), ("DP", "PD")[wave],
                    True, wave, 64)
