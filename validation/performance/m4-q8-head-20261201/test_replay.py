# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from replay import HERE, SHAPES, assess, sha, summarize_rounds


class M4ArchiveTests(unittest.TestCase):
    def test_archived_runs(self):
        for model, shape in SHAPES.items():
            with self.subTest(model=model):
                summary = assess(HERE / f"{model}.jsonl", model)
                self.assertEqual(summary, json.loads((HERE / f"{model}.json").read_bytes()))
                self.assertTrue(summary["passed"], "default dispatch requires both row counts to qualify")
                self.assertEqual(summary["head_shape"], shape)
                self.assertEqual([s["exact_replays"] for s in summary["sessions"].values()], [64, 64])

    def test_initial_gpt2_context_failed_before_sampling(self):
        rows = list(map(json.loads, (HERE / "gpt2-initial.jsonl").read_bytes().splitlines()))
        self.assertEqual([r["event"] for r in rows], ["start"])
        self.assertEqual(rows[0]["builds"], json.loads((HERE / "manifest.json").read_bytes())["builds"])
        self.assertIn("invalid GPT-2 context limit", (HERE / "gpt2-initial.txt").read_text())
        context_only = list(map(json.loads, (HERE / "gpt2-context-only.jsonl").read_bytes().splitlines()))
        self.assertEqual([r["event"] for r in context_only], ["start"])
        self.assertIn("attentionProbeRoutes", (HERE / "gpt2-context-only.txt").read_text())

    def test_prior_llama_outputs(self):
        def signatures(path):
            return {
                r["sessions"]: r["result"]
                for r in map(json.loads, path.read_bytes().splitlines())
                if r["event"] == "warm"
            }

        prior = HERE.parent / "q4-attention-neon-20261124" / "events.jsonl"
        self.assertEqual(signatures(prior), signatures(HERE / "llama32-3b.jsonl"))

    def test_profiles(self):
        expected = json.loads((HERE / "llama32-3b.json").read_bytes())["profile_sha256"]
        profiles = json.loads((HERE / "profiles/summary.json").read_bytes())
        self.assertEqual(expected.keys(), profiles.keys())
        for key, entry in profiles.items():
            self.assertEqual(entry["original_sha256"], expected[key])
            self.assertEqual(entry["published_sha256"], sha(HERE / "profiles" / f"{key}.pb.gz"))
            self.assertEqual(sum(entry["flat_cpu_ms"].values()), entry["total_cpu_ms"])
            self.assertGreater(entry["head_flat_cpu_ms"], 0)

    def test_changes_rejected(self):
        source = (HERE / "gpt2.jsonl").read_bytes()
        cases = [
            ("start", ("builds", "A", "runtime"), "wrong-commit"),
            ("ready", ("result", "head_shape"), [40000, 768]),
            ("ready", ("result", "native_q8"), True),
            ("decode", ("label",), "wrong"),
            ("decode", ("result", "Signature", "Logits"), "a" * 64),
            ("decode", ("result", "Signature", "KV"), "0" * 64),
            ("decode", ("result", "Ns"), [1]),
        ]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "changed.jsonl"
            for event, keys, replacement in cases:
                with self.subTest(event=event, keys=keys):
                    rows = list(map(json.loads, source.splitlines()))
                    item = next(r for r in rows if r["event"] == event)
                    for k in keys[:-1]:
                        item = item[k]
                    item[keys[-1]] = replacement
                    path.write_text("\n".join(map(json.dumps, rows)) + "\n")
                    with self.assertRaises(ValueError):
                        assess(path, "gpt2")
            path.write_bytes(source[: source.rfind(b"\n", 0, -1) + 1])
            with self.assertRaises(ValueError):
                assess(path, "gpt2")

    def test_overlapping_repeats_do_not_qualify(self):
        # The candidate mean wins every round, but one candidate sample is
        # slower than either baseline. Pairing alone must not admit this case.
        spec = json.loads((HERE / "protocol.json").read_bytes())
        runs = [(i // 4, {"A": 100, "a": 102, "B": 84, "b": 103}) for i in range(8)]
        result = summarize_rounds(runs, 2, spec)
        self.assertEqual((result["wins"], result["separated_rounds"], result["passed"]), (8, 0, False))

    def test_cli_logits(self):
        cli = json.loads((HERE / "cli.json").read_bytes())
        for key in ("candidate_text", "resident_text"):
            sections = cli[key]
            self.assertEqual(sections["timed_source"], sections["reviewed"])
            self.assertGreater(sections["reviewed"]["bytes"], 0)
            self.assertRegex(sections["reviewed"]["sha256"], r"^[0-9a-f]{64}$")
        examined = set()
        for c in cli["cases"]:
            arm = c["outputs"]["A"]
            self.assertEqual(arm, c["outputs"]["B"])
            self.assertEqual(len(arm["ids"]), 4)
            self.assertEqual(len(arm["logits_sha256_le_f32"]), 4)
            for digest in arm["logits_sha256_le_f32"]:
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertEqual(c["vocab"], SHAPES[c["model"]][0])
            fmt = c["flags"][c["flags"].index("-weight-format") + 1]
            examined.add((c["model"], fmt, c["q4_neon"]))
        self.assertEqual(
            examined,
            {
                ("llama32-3b", "q4-mixed", ""),
                ("llama32-3b", "q4-mixed", "all+attention"),
                ("qwen25", "q8", ""),
                ("gpt2", "q8", ""),
                ("gpt2", "f32", ""),
            },
        )


if __name__ == "__main__":
    unittest.main()
