# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest

from release import decide, read


class PublishedValuePassStudy(unittest.TestCase):
    def test_replay(self):
        self.assertEqual(decide(), read("decision.json"))
