# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import unittest

from release import decide, read


class QwenHeadStudyTest(unittest.TestCase):
    def test_replay_selects_published_arm(self):
        self.assertEqual(decide(), read(Path(__file__).parent / "decision.json"))
