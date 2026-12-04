# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import unittest

from study_release import read, replay


class IsolatedQwenPublicationTest(unittest.TestCase):
    def test_raw_replays_select_the_published_runtime(self):
        study = Path(__file__).resolve().parent
        self.assertEqual(replay(study), read(study/"decision.json"))
