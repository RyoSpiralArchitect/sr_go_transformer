# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

from copy import deepcopy
import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.confirm.functional import check


class SyntheticHandoff(unittest.TestCase):
    def setUp(self):
        self.result = json.loads((check.HERE / "result.json").read_text())
        self.builds = self.result["builds"]

    def test_receipts(self):
        self.assertEqual(self.result, check.verify(self.builds))
        r = self.builds["F"]["result"]
        self.assertEqual(r["response"]["count"], 64)
        self.assertGreater(r["response"]["distinct"], 1)
        self.assertEqual([x["scratch"] for x in r["boundaries"]], [0, 131072, 131072, 0, 0, 0])
        for a in "MF":
            b = self.builds[a]["result"]["boundaries"]
            for k in ("kv", "logits"):
                self.assertEqual(b[1][k], b[4][k])
                self.assertNotEqual(b[1][k], b[5][k])

    def test_preserved_attempts(self):
        first = check.HERE / "first"
        self.assertIn("unexpected completion 1024 64 1 length", (first / "main.txt").read_text())
        m = self.builds["M"]
        self.assertEqual(m["executable"], "09e742817fb503d1ec27f2d14c93b182bfb9c04b1ac098cd98d8948831ca4a4c")
        prefix = (first / "power-stop.txt").read_text()
        self.assertEqual(len(prefix.splitlines()), 6)
        self.assertTrue(m["receipt"].startswith(prefix))

    def test_scratch_and_response(self):
        rec = self.builds["F"]["receipt"]
        for invalid in (
            rec.replace("131072", "0", 1),
            rec.replace("response 1024 64", "response 1024 63"),
            rec.replace("PASS", ""),
            rec.replace("shape 1024 2", "shape 1024 3"),
        ):
            with self.assertRaises(ValueError):
                check.parse(invalid, "F")

    def test_divergence(self):
        for key in ("logits", "kv", "digest"):
            builds = deepcopy(self.builds)
            f = builds["F"]
            target = f["result"]["response"] if key == "digest" else f["result"]["boundaries"][2]
            f["receipt"] = f["receipt"].replace(target[key], "0" * 64)
            f["result"] = check.parse(f["receipt"], "F")
            with self.assertRaisesRegex(ValueError, "divergence"):
                check.verify(builds)
