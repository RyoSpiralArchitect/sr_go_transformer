# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ffn_witness import HERE, verify


class TestFFNRouteWitness(unittest.TestCase):
    def test_published_routes(self):
        result = verify(HERE / "ffn-witness.jsonl")
        self.assertTrue(result["passed"])
        per_site = result["counts"]["B"]["2"]
        self.assertEqual(sum(site["four"] for site in per_site.values()), 7 * 28 * (2048 + 2048 + 768))

    def test_wrong_site_dispatch_or_activation(self):
        rows = list(map(json.loads, (HERE / "ffn-witness.jsonl").read_bytes().splitlines()))
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "journal"
            for field in ("gate_count", "up_output", "down_input", "release_single", "binary", "signature"):
                with self.subTest(field=field):
                    records = copy.deepcopy(rows)
                    both = next(r for r in records if r["event"] == "forward" and r["arm"] == "B"
                                and r["sessions"] == 2)
                    single = next(r for r in records if r["event"] == "forward" and r["arm"] == "A"
                                  and r["sessions"] == 1)
                    sites = both["witness"]["sites"]
                    if field == "gate_count":
                        sites["gate"]["four_calls"] -= 1
                    elif field == "up_output":
                        sites["up"]["outputs"] = sites["gate"]["outputs"]
                    elif field == "down_input":
                        sites["down"]["inputs"] = "0" * 64
                    elif field == "release_single":
                        single["witness"]["sites"]["up"]["four_calls"] = 1
                    elif field == "binary":
                        both["binary"] = "0" * 64
                    else:
                        both["witness"]["signature"]["IDs"] = []
                    p.write_text("\n".join(map(json.dumps, records)))
                    with self.assertRaises(ValueError):
                        verify(p)
