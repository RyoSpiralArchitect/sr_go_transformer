# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest
from unittest.mock import patch

import reference


class RealHeadRoutes(unittest.TestCase):
    def test_ordinary_dispatch_and_all_logits(self):
        self.assertTrue(reference.verify()["passed"])

    def test_wrong_two_row_route(self):
        obs = reference.read(reference.HERE / "routing.json")
        obs["cases"]["2"]["calls"][2]["four_calls"] -= 1
        with self.assertRaisesRegex(ValueError, "tile calls"):
            reference.validate(obs, reference.read(reference.HERE / "routing-build.json"))

    def test_intermediate_input_or_logit_differs(self):
        original = reference.read
        for field in ("input_sha256", "output_sha256"):
            def altered(path):
                data = original(path)
                if path.name == "routing.json":
                    data["cases"]["2"]["calls"][4][field] = "0" * 64
                return data
            with self.subTest(field=field), patch.object(reference, "read", side_effect=altered):
                with self.assertRaisesRegex(ValueError, "inputs or complete logits"):
                    reference.verify()
