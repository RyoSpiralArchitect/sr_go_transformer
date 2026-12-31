# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Validator tests only. No timing data is produced here."""
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest

import study
import checks

study.paths(os.environ.get("TEST_REPO", Path(__file__).resolve().parents[3]))
import screen


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = screen.reference()
        historic = screen.load()[0]["bits"]["rows"]
        cls.setup = historic[0]
        cls.old = {(x["Case"]["Order"], x["Cap"]): x for x in historic[1:]}
        for r in screen.admission.load()[0]["bits"]["P"]["rows"][1:3]:
            cls.old[r["Case"]["Order"], 2] = dict(r, Cap=2)

    def form(self, kind):
        output = [self.setup]
        if kind == "bits":
            output.extend(dict(active=i // 2, wide=i % 2, scratch=1, slot=[c * 64 for c in "abcd"])
                          for i in range(4))
        for case in study.plan(kind):
            cap = 1 if case["Group"] == "default" else 2
            row = copy.deepcopy(self.old[case["Order"], cap])
            count = study.VECTORS.get(case["Order"], 0) if cap == 2 else 0
            wide = count if case["Arm"] == "P" else 0
            row.update(Case=case, Wide=wide, Mixed=row["Mixed"] + wide)
            if kind == "bits":
                row.update(Captured=count, Activation="b"*64 if count else "")
            else:
                row.pop("Probe")
            output.append(row)
        return output

    def test_numeric(self):
        rows = self.form("bits")
        obs = checks.numerical(rows, self.ref)
        self.assertEqual([len(x["Logits"]) for x in obs], [3, 3, 7, 7])
        self.assertEqual(obs[1]["Logits"], self.ref[2]["H", 64, 8]["Logits"][1:4])

    def test_omissions(self):
        for where, field, value in [(3, "wide", 1), (5, "Wide", 3), (6, "Mixed", 0),
                                    (5, "Activation", "a" * 64), (7, "Captured", 2),
                                    (-1, "Cap", 2), (-2, "Mixed", 6)]:
            with self.subTest(field=field):
                rows = self.form("bits")
                rows[where][field] = value
                with self.assertRaises(ValueError):
                    checks.numerical(rows, self.ref)

    def test_parity_and_memory(self):
        for field in ("KV", "Logits", "End"):
            rows = self.form("bits")
            rows[5]["Probe"][0][field] = 0
            with self.assertRaisesRegex(ValueError, "logits or KV"):
                checks.numerical(rows, self.ref)
        for field in ("kv_allocated_bytes", "workspace_float_bytes", "ticks", "released"):
            rows = self.form("bits")
            rows[6]["Stats"][field] += 1
            with self.assertRaises(ValueError):
                checks.numerical(rows, self.ref)

    def isolated(self):
        captures = checks.numerical(self.form("bits"), self.ref)
        want = [d for f in captures for d in f["Logits"]]
        signature = sha256(json.dumps(want, separators=(",", ":")).encode()).hexdigest()
        proof = dict(alloc=[1, 1], verified=want, vectors=["e"*64]*20, workers=4, ps=4)
        rows = [self.setup, proof]
        for i in range(-1, 24):
            for a in study.CROSS[i % 4]:
                n = 100 if a == "D" else 97
                rows.append(dict(round=i, arm=a, calls=20, first=max(0, i)%20, rss=1,
                                 ns=n, cpu=n, digest=signature))
        return rows, self.ref, captures, list(proof["vectors"])

    def test_replay_guards(self):
        self.assertFalse(checks.isolated(*self.isolated())["missed"])
        for i, field, value in [(1, "alloc", [1, 2]), (1, "vectors", []), (1, "verified", []),
                                (1, "ps", 1), (2, "round", 0), (4, "arm", "P"), (5, "calls", 19),
                                (-1, "first", 4), (7, "digest", ""), (6, "ns", 0)]:
            with self.subTest(field=field):
                args = self.isolated()
                args[0][i][field] = value
                with self.assertRaises(ValueError):
                    checks.isolated(*args)
        args = self.isolated()
        args[0].pop()
        with self.assertRaises(ValueError):
            checks.isolated(*args)

    def test_speed_gates(self):
        for field, gate in (("ns", "elapsed"), ("cpu", "cpu")):
            args = self.isolated()
            for row in args[0][4:]:
                if row["arm"] == "P":
                    row[field] = 98
            self.assertEqual(checks.isolated(*args)["missed"], [gate])
        for offset, gate in ((0, "first"), (12, "second")):
            args = self.isolated()
            for row in args[0][4:]:
                if row["arm"] == "P" and offset <= row["round"] < offset+7:
                    row["ns"] = 100
            self.assertEqual(checks.isolated(*args)["missed"], ["wins", gate])

    def test_actor(self):
        rows = self.form("actor")
        results = checks.actor(rows, self.ref)
        self.assertEqual(len(rows), 83)
        self.assertEqual(len(results["ms"]), 5)
        self.assertEqual(len(results["missed"]), 8)
        for name in study.GROUPS:
            self.assertEqual(results["ms"][name]["lead"]["ratio"], 1.)
            self.assertEqual(len(results["ms"][name]["gap7"]["ratios"]), 8)
        rows[1]["Activation"] = ""
        with self.assertRaises(ValueError):
            checks.actor(rows, self.ref)

    def test_balance(self):
        for j, name in enumerate(study.GROUPS):
            cases = [x for x in study.plan("actor") if x["Group"] == name]
            first = [(x["Order"], x["Arm"]) for x in cases[::2]]
            self.assertEqual(sum(a == "D" for _, a in first), 4)
            self.assertEqual(len(set(first)), 2 if name == "single" else 4)
            s = checks.summary([(1, 1 if study.CROSS[(i+j) % 4] == "DP" else 2)
                                for i in range(8)], offset=j)
            self.assertEqual((s["DP"], s["PD"]), (1, 2))


if __name__ == "__main__":
    unittest.main()
