# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Negative and positive controls for the held three-row study."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import export_probes as probes
import projection
import screen


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.record = screen.load()
        cls.ref = screen.reference()

    def test_all_stages(self):
        early, late = screen.verify(self.data, self.record)
        self.assertEqual(early["wins"], 0)
        self.assertAlmostEqual(early["ratio"], 1.5855342351)
        self.assertAlmostEqual(late["ratio"], 1.0125711745)
        results = self.record["results"]
        self.assertEqual(len(results["actor"]["issues"]), 8)
        self.assertEqual((results["split"]["choice"], results["wide"]["choice"]), ("H", "B"))
        self.assertFalse(results["wide"]["model_gate"])

    def test_plans(self):
        for name in ("bits", "actor"):
            raw = (json.dumps(probes.plan(name), indent=2) + "\n").encode()
            self.assertEqual(sha256(raw).hexdigest(), self.record["builds"][name]["plan"])

    def test_boundary_missing_or_changed(self):
        run = deepcopy(self.data["boundary-D"])
        with self.assertRaisesRegex(ValueError, "inventory"):
            screen.boundary(dict(self.data, **{"boundary-D": run[:-1]}))
        run[0]["width"][4] += 1
        with self.assertRaisesRegex(ValueError, "boundary schedule"):
            screen.boundary(dict(self.data, **{"boundary-D": run}))

    def test_short_host_log(self):
        run = deepcopy(self.data["actor"])
        run["host"] = run["host"][:2] + run["host"][-1:]
        with self.assertRaisesRegex(ValueError, "host"):
            screen.verify(dict(self.data, actor=run), self.record)

    def test_mixed_route(self):
        run = deepcopy(self.data["bits"])
        run["rows"][2]["Mixed"] = 7
        with self.assertRaisesRegex(ValueError, "Q8 route"):
            screen.clients(run, "bits", *self.ref)

    def test_stream_slots(self):
        for name in ("bits", "actor"):
            fields = ["IDs", "Prompt", "Reason", "Text", "Times"]
            if name == "bits":
                fields.append("Probe")
            for order, slot in (("AH", 2), ("A", 1)):
                original = next(row for row in self.data[name]["rows"][1:]
                                if row["Case"]["Order"] == order)
                for field in fields:
                    with self.subTest(name=name, order=order, field=field):
                        row = deepcopy(original)
                        row[field][slot:] = [row[field][0]]
                        with self.assertRaisesRegex(ValueError, "stream slots|unused"):
                            screen.check_row(row, row["Case"], name == "bits", *self.ref)

    def test_no_decision_alongside_hold(self):
        with TemporaryDirectory() as tmp, patch.object(probes, "HERE", Path(tmp)):
            (probes.HERE / "decision.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "decision"):
                probes.load()

    def test_digest(self):
        for field in ("KV", "Logits"):
            run = deepcopy(self.data["bits"])
            run["rows"][3]["Probe"][0][field] = "0" * 64
            with self.assertRaisesRegex(ValueError, "logits or KV"):
                screen.clients(run, "bits", *self.ref)

    def test_actor_resources(self):
        for key in ("kv_allocated_bytes", "workspace_float_bytes", "active", "coalesced_tokens"):
            run = deepcopy(self.data["actor"])
            run["rows"][2]["Stats"][key] += 1
            with self.assertRaisesRegex(ValueError, "storage|release|accounting"):
                screen.clients(run, "actor", *self.ref)

    def test_actor_order_and_clocks(self):
        run = deepcopy(self.data["actor"])
        row = run["rows"][2]
        row["Case"]["Order"] = "HA"
        with self.assertRaisesRegex(ValueError, "cap schedule"):
            screen.clients(run, "actor", *self.ref)
        row["Case"]["Order"] = "AH"
        row["Times"][1][-1] = row["Times"][1][-2]
        with self.assertRaisesRegex(ValueError, "clock"):
            screen.clients(run, "actor", *self.ref)

    def test_q4_witness(self):
        for field, value in (("alloc", 1), ("checked_alloc", True), ("pair", "0" * 64),
                             ("digest", "0" * 64), ("cpu_us", 0), ("round", 0)):
            run = deepcopy(self.data["wide"])
            run["rows"][-1][field] = value
            with self.assertRaises(ValueError):
                projection.score("wide", run, {})

    def test_q4_coverage(self):
        run = deepcopy(self.data["split"])
        run["rows"].pop()
        with self.assertRaises(ValueError):
            projection.score("split", run, {})
        run["allocations"].pop("go1.22.12")
        with self.assertRaisesRegex(ValueError, "compiler coverage"):
            projection.score("split", run, {})

    def test_q4_thresholds(self):
        stats = dict(ratio=1.10, first=1.15, second=1.15, cpu=1.15)
        shapes = {"down": dict(ratio=1.20)}
        self.assertTrue(projection.passes(stats, shapes, "R"))
        for key in stats:
            self.assertFalse(projection.passes({**stats, key: stats[key] + 1e-8}, shapes, "R"))
        self.assertFalse(projection.passes(stats, {"down": dict(ratio=1.20001)}, "R"))

    def test_cannot_promote(self):
        record = deepcopy(self.record)
        record["results"]["wide"]["model_gate"] = True
        with self.assertRaisesRegex(ValueError, "changed results"):
            screen.verify(self.data, record)


if __name__ == "__main__":
    unittest.main()
