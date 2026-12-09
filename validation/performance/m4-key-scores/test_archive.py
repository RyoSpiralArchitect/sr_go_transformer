# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest
from release import decision, value_release


class KeyScoreStudy(unittest.TestCase):
    def test_replay(self):
        self.assertEqual(decision(), value_release.read("decision.json"))

    def test_llama_gate_screen(self):
        from llama_score import replay
        self.assertEqual(replay(), value_release.read("llama/gate-result.json"))
