# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest

from compare import HERE, load, score


class LlamaGateStudy(unittest.TestCase):
    def test_replay(self):
        result = score(HERE)
        self.assertEqual(result, load(HERE, "result.json"))
        self.assertTrue(result["exact"])
        self.assertFalse(result["cells"]["1024x1"]["passed"])
        self.assertFalse(result["passed"])


class LlamaTailStudy(unittest.TestCase):
    def test_follow_up(self):
        from tail.score import score as replay
        result = replay()
        self.assertEqual(result, load(HERE, "tail/result.json"))
        for row in result["diagnostic"]["comparisons"]:
            delta = row["delta"]
            self.assertEqual(delta["ns"], sum(delta[k] for k in ("start", "body", "finish", "outside")))

    def test_no_exceedance_is_unresolved(self):
        from tail.score import diagnostic, read
        rows = read(HERE / "tail", "diagnostic")
        quiet = [r for r in rows if max(r["sample"]["ns"]) <= 100_000_000]
        self.assertTrue(quiet)
        self.assertEqual(diagnostic(quiet)["controls"]["over"], dict(count=0, Stream=None, Noop=None))


class LlamaACStudy(unittest.TestCase):
    def test_replay(self):
        from ac.measurements import score as replay
        results = replay()
        self.assertEqual(results, load(HERE, "ac/result.json"))
        self.assertTrue(results["ordinary"]["repeat"])
        self.assertFalse(results["sharing"]["advance"])

    def test_wrong_assignment(self):
        from ac.measurements import read, validate_worker
        st = read(HERE / "ac", "cpu")[0]["sample"]["Workers"][0]
        st["Tiles"][0] -= 8
        with self.assertRaisesRegex(ValueError, "coverage"):
            validate_worker(st, True)
        st["Tiles"][1] += 8
        validate_worker(st, False)
        with self.assertRaisesRegex(ValueError, "fixed assignment"):
            validate_worker(st, True)
