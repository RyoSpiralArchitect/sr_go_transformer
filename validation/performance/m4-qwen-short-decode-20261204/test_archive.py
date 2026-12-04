# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import unittest

from release import decide, read

HERE = Path(__file__).resolve().parent


class ShortQwenArchiveTest(unittest.TestCase):
    def test_raw_replay_matches_decision(self):
        self.assertEqual(decide(), read(HERE / "decision.json"))
