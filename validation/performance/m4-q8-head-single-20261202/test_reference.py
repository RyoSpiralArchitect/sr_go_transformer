# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest

import reference


class OrdinaryHeadRoutes(unittest.TestCase):
    def test_archived_observations(self):
        self.assertTrue(reference.verify()["passed"])

    def test_wrong_single_kernel_and_full_logit(self):
        manifest = reference.HERE / "ablation.build.json"
        for field, value, message in (("single_calls", 32064, "wrong native kernel"),
                                      ("output_sha256", "0"*64, "complete logits")):
            report = reference.read(reference.HERE / "ablation.json")
            report["cases"]["1"]["calls"][3][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, message):
                reference.validate("B", report, reference.read(manifest), reference.probe.sha(manifest))
