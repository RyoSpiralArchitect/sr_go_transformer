# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import shutil
import tempfile
import unittest

import stage_qwen_replay as replay


class FrozenQwen(unittest.TestCase):
    def test_isolate_measured_tool_only(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            frozen = root / replay.FROZEN
            frozen.parent.mkdir(parents=True)
            frozen.write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "changed historical"):
                replay.stage(root, root / "bad")
            shutil.copyfile(replay.ROOT / replay.FROZEN, frozen)
            (root / "scripts").mkdir()
            (root / "testdata/probes").mkdir(parents=True)
            live = root / "scripts/compare_inference.py"
            live.write_bytes(b"current")
            (root / "scripts/quant_quality.py").write_bytes(b"shared")
            target = root / "copy"
            replay.stage(root, target)
            self.assertEqual((target / "scripts/compare_inference.py").read_bytes(),
                             frozen.read_bytes())
            self.assertEqual((target / "scripts/quant_quality.py").read_bytes(), b"shared")
            self.assertEqual(live.read_bytes(), b"current")
            with self.assertRaises(FileExistsError):
                replay.stage(root, target)
            with self.assertRaisesRegex(ValueError, "outside validation"):
                replay.stage(root, root / "validation/subdir")
