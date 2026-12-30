# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

"""Test the context sweep overlay in a clean N checkout, with native route coverage."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
from order.residency.attention.row.waits import verify
from order.panel import load, probe, require


def check(src):
    main = src / verify.MAIN
    require(probe.sha(main) == load(HERE, "verified-compact.json")["N"]["runtime"], "wrong runtime")
    env = dict(probe.isolated_go_environment(), GOMEMLIMIT="1GiB")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        runtime = tmp / "monolith.go"
        shutil.copyfile(main, runtime)
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-S",
                "-c",
                "from pathlib import Path; import sys; from context_sweep_current import instrument_context_sweep as add; add(Path(sys.argv[1]),True)",
                runtime,
            ],
            cwd=src / "scripts",
            check=True,
        )
        test = tmp / "check_test.go"
        code = (
            verify.stage.rep(verify.bounds.fixture(), "import (", 'import (\n"time"')
            + (HERE / "stagecheck.go.txt").read_text()
        )
        test.write_text(verify.stage.export.formatted(code))
        overlay = tmp / "overlay.json"
        files = {
            main: runtime,
            main.parent / "context_sweep_timing.go": src / "testdata/probes/context_sweep_timing.go",
            main.parent / "context_sweep_pending_test.go": test,
        }
        require(not any(f.exists() for f in files if f != main), "existing overlay")
        overlay.write_text(json.dumps({"Replace": {str(k): str(v) for k, v in files.items()}}))
        result = subprocess.run(
            [
                "go",
                "test",
                "-count=1",
                "-v",
                "-run",
                "^TestPendingStageAttribution$",
                "-overlay",
                overlay,
                "./cmd/monolith",
            ],
            cwd=src,
            env=env,
            text=True,
            capture_output=True,
            timeout=240,
        )
        require(result.returncode == 0, (result.stdout + result.stderr)[-1450:])
        cases = [l.split()[1:] for l in result.stdout.splitlines() if l.startswith("stages ")]
        require(len(cases) == 4, "incomplete stage checks")
        return dict(
            runtime=probe.sha(main),
            overlay=probe.sha(runtime),
            fields=[
                "rows",
                "reference_kv",
                "linear",
                "joined",
                "attention",
                "head",
                "logits_and_new_kv_sha256",
            ],
            cases=cases,
        )


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1]).resolve()), indent=2))
