# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
import unittest

import sampler_bench
import verify_publication as publication


def sample_rows():
    for pair, order in enumerate(sampler_bench.ORDERS, 1):
        for arm in order:
            metrics = {}
            for size in sampler_bench.SIZES:
                elapsed = 100 if arm == "A" else (105 if size == 258 else 90)
                metrics[str(size)] = [str(elapsed), 100 + (arm == "B"), 7]
            yield {"pair": pair, "arm": arm, "metrics": metrics}


def serialize(rows):
    return b"\n".join(json.dumps(r).encode() for r in rows)


class PublicationReplay(unittest.TestCase):
    def test_archived_sampler(self):
        raw = (publication.HERE / "bench.jsonl").read_bytes()
        self.assertEqual(publication.sampler_score(raw), publication.read("bench-score.json"))

    def test_sampler_limits(self):
        self.assertTrue(publication.sampler_score(serialize(sample_rows()))["passed"])
        for shape, index, value, pairs in (
            ("258", 0, "105.001", 8),       # Small-vocabulary regression cap.
            ("32768", 0, "90.001", 8),     # Large-vocabulary improvement floor.
            ("50257", 0, "100", 2),        # Only six strict wins.
            ("151936", 1, 102, 8),         # Median bytes grow by more than one.
            ("32768", 2, 8, 8),            # Median allocation count grows.
        ):
            with self.subTest(shape=shape, value=value):
                rows = list(sample_rows())
                for row in rows:
                    if row["arm"] == "B" and row["pair"] <= pairs:
                        row["metrics"][shape][index] = value
                score = publication.sampler_score(serialize(rows))
                self.assertFalse(score["shapes"][shape]["passed"])
                self.assertFalse(score["passed"])

    def test_reject_incomplete_or_invalid_raw(self):
        rows = list(sample_rows())
        with self.assertRaisesRegex(ValueError, "schedule"):
            publication.sampler_score(serialize(rows[:-1]))
        rows[-1]["metrics"]["258"][0] = "0"
        with self.assertRaisesRegex(ValueError, "measurement"):
            publication.sampler_score(serialize(rows))

    def test_selection_requires_both_passes_and_matches_raw(self):
        raw = b"benchmark journal"
        for sampler in (False, True):
            for http in (False, True):
                expected = "B" if sampler and http else "A"
                decision = dict(sampler_passed=sampler, http_passed=http, shipped=expected,
                                bench_jsonl_sha256=hashlib.sha256(raw).hexdigest())
                self.assertEqual(publication.chosen_arm(sampler, http, decision, raw), expected)
                for bad in ({"shipped": "B" if expected == "A" else "A"},
                            {"sampler_passed": not sampler}, {"http_passed": not http},
                            {"bench_jsonl_sha256": "0" * 64}):
                    with self.assertRaisesRegex(ValueError, "decision"):
                        publication.chosen_arm(sampler, http, {**decision, **bad}, raw)


if __name__ == "__main__":
    unittest.main()
