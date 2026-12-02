# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import gzip
import hashlib
import json
from pathlib import Path
import unittest


class ReleaseProfile(unittest.TestCase):
    def test_release_and_samples(self):
        study = Path(__file__).resolve().parent
        report = json.loads((study / "profile.json").read_bytes())
        baseline = json.loads((study / "builds.json").read_bytes())["A"]
        self.assertEqual((report["revision"], report["binary"]), (baseline["revision"], baseline["binary"]))
        self.assertEqual(report["case"], {"sessions": 2, "prefix": 128, "kv": "f16"})
        self.assertEqual(report["replays"], 4)
        profile = (study / "release-2.pb.gz").read_bytes()
        self.assertEqual(report["profile_sha256"], hashlib.sha256(profile).hexdigest())
        self.assertNotIn(b"/Users/", gzip.decompress(profile))
        self.assertEqual(sum(report["flat_cpu_ms"].values()), report["total_cpu_ms"])
