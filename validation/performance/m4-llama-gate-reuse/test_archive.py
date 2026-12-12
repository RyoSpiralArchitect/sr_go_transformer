# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest

from compare import HERE, load, score


class LlamaGateStudy(unittest.TestCase):
    def test_replay(self):
        result = score(HERE)
        self.assertEqual(result, load(HERE, "result.json"))
        self.assertTrue(result["exact"])
        self.assertFalse(result["cells"]["1024x1"]["passed"])
        self.assertFalse(result["passed"])
