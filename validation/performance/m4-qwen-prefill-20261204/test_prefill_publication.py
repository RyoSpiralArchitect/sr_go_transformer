# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path
import unittest

source = Path(__file__).with_name("release.py")
spec = importlib.util.spec_from_file_location("qwen_prefill_release", source)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class PublicationTest(unittest.TestCase):
    def test_three_phases_reproduce_the_published_decision(self):
        expected = release.read(release.HERE / "decision.json")
        self.assertEqual(release.decision(release.HERE), expected)
