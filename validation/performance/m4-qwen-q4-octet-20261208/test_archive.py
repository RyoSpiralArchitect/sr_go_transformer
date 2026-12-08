# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest

from release import HERE, decide, read


class PublishedOctetStudy(unittest.TestCase):
    def test_replay(self):
        self.assertEqual(decide(), read(HERE / "decision.json"))
