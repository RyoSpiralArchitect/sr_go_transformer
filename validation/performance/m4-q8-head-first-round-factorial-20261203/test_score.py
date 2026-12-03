# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from score import factor_effects, score

HERE = Path(__file__).resolve().parent


class FirstRoundFactorial(unittest.TestCase):
    def test_archived_result(self):
        journal = HERE / "events.jsonl"
        report = score(journal)
        self.assertEqual(report, json.loads((HERE / "results.json").read_bytes()))
        self.assertEqual((report["exact_replays"], report["processes"]), (64, 16))
        totals = Counter()
        for row in map(json.loads, journal.read_bytes().splitlines()):
            if row["event"] == "decode":
                totals[row["panel"], row["cell"], row["arm"]] += sum(row["result"]["Ns"])
        for cell in report["cells"]:
            times = {arm: totals[cell["panel"], cell["cell"], arm] for arm in "AC"}
            self.assertEqual(cell["total_ns"], times)
            self.assertEqual(cell["c_over_a"], times["C"] / times["A"])
        for panel in range(2):
            cells = [c for c in report["cells"] if c["panel"] == panel]
            self.assertCountEqual([(c["warm"], c["timed"]) for c in cells],
                                  [(w, t) for w in ("AC", "CA") for t in ("AC", "CA")])

    def test_tampered_journal(self):
        events = list(map(json.loads, (HERE / "events.jsonl").read_bytes().splitlines()))
        pids = {r["arm"]: r["pid"] for r in [e for e in events if e["event"] == "ready"][:2]}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.jsonl"
            for change in ("warm order", "timed order", "process", "truncated"):
                with self.subTest(change=change):
                    rows = events.copy()
                    if change == "truncated":
                        rows.pop()
                    else:
                        kind = "warm" if change == "warm order" else "decode"
                        i = next(i for i, e in enumerate(rows) if e["event"] == kind)
                        row = rows[i].copy()
                        other = "C" if row["arm"] == "A" else "A"
                        row["pid"] = pids[other]
                        if change != "process":
                            row["arm"] = other
                        if change == "timed order":
                            row["label"] = row["label"].translate(str.maketrans("ABab", "BAba"))
                        rows[i] = row
                    path.write_text("\n".join(map(json.dumps, rows)))
                    with self.assertRaises(ValueError):
                        score(path)

    def test_factor_classifications(self):
        def cells(values):
            return [dict(panel=p, warm=w, timed=t, total_ns={"C": value, "A": 19})
                    for p, table in enumerate(values)
                    for (w, t), value in zip((("AC", "AC"), ("AC", "CA"),
                                              ("CA", "AC"), ("CA", "CA")), table)]

        late, early = "consistently_late_slower", "consistently_early_slower"
        # Tables are warm-order rows, timed-order columns. A lower C/A favors C.
        cases = [
            ([[2, 2, 1, 1]] * 2, late, "unresolved", [1, 1]),
            ([[1, 2, 1, 2]] * 2, "unresolved", early, [1, 1]),
            ([[4, 2, 2, 1]] * 2, late, late, [1, 1]),
            ([[2, 1, 1, 2]] * 2, "unresolved", "unresolved", [4, 4]),
            ([[2, 2, 1, 1], [1, 1, 2, 2]], "unresolved", "unresolved", [1, 1]),
            # (21/19)/(20/19) and its reciprocal land exactly on the strict cutoffs.
            ([[21, 21, 20, 20]] * 2, "unresolved", "unresolved", [1, 1]),
            ([[20, 20, 21, 21]] * 2, "unresolved", "unresolved", [1, 1]),
        ]
        for values, warm, timed, interactions in cases:
            with self.subTest(values=values):
                effects, interaction = factor_effects(cells(values), 1.05)
                self.assertEqual(effects["warm"]["classification"], warm)
                self.assertEqual(effects["timed"]["classification"], timed)
                self.assertEqual([p["ratio"] for p in interaction], interactions)
