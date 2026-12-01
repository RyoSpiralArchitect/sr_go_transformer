# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from assess import HERE, all_models, assess
from micro import MODES, ORDERS
from study import PRIOR, SPEC, golden, probe


class TestQ4DefaultMeasurements(unittest.TestCase):
    def test_archive(self):
        self.assertEqual(all_models(HERE), json.loads((HERE / "results.json").read_bytes()))

    def test_reject_incomplete_or_incorrect_observations(self):
        rows = list(map(json.loads, (HERE / "gpt2.jsonl").read_bytes().splitlines()))
        with TemporaryDirectory() as d:
            path = Path(d) / "changed.jsonl"
            for event, branch, keys, value in [
                ("ready", "B", ("result", "routing", "ffn"), 0),
                ("ready", "A", ("result", "native_q8"), False),
                ("decode", None, ("label",), "other"),
                ("decode", None, ("result", "Signature", "KV"), "a" * 64),
                ("decode", None, ("result", "Signature", "Logits"), "b" * 64),
                ("decode", None, ("result", "Ns"), [-1] * 7),
                ("complete", None, ("memory", "free_percent"), 101),
            ]:
                with self.subTest(event=event, keys=keys):
                    index = next(
                        i
                        for i, r in enumerate(rows)
                        if r["event"] == event and (not branch or r["arm"] == branch)
                    )
                    changed = json.loads(json.dumps(rows[index]))
                    item = changed
                    for key in keys[:-1]:
                        item = item[key]
                    item[keys[-1]] = value
                    path.write_text(
                        "\n".join(map(json.dumps, [*rows[:index], changed, *rows[index + 1 :]])) + "\n"
                    )
                    with self.assertRaises(ValueError):
                        assess("gpt2", path)
            path.write_text("\n".join(map(json.dumps, rows[:-1])) + "\n")
            with self.assertRaises(ValueError):
                assess("gpt2", path)

            path.write_bytes((HERE / "gpt2.jsonl").read_bytes() + b"null\n")
            with self.assertRaises(ValueError):
                assess("gpt2", path)

    def test_complete_cli_vectors(self):
        report = json.loads((HERE / "cli.json").read_bytes())
        self.assertEqual(
            {k: v["runtime"] for k, v in report["builds"].items()},
            dict(A=SPEC["base"], B=SPEC["candidate"]),
        )
        seen = set()
        for case in report["cases"]:
            model = case["model"]
            source, ready, _ = golden(model)
            self.assertEqual(
                (case["revision"], case["vocab"]), (source["revision"], ready["head_shape"][0])
            )
            storage = case["flags"][case["flags"].index("-weight-format") + 1]
            modes = {"A/unset", "B/unset"}
            if storage == "q4-mixed" and model != "qwen25":
                modes.update(("B/0", "B/all+attention"))
            self.assertEqual(set(case["outputs"]), modes)
            for out in case["outputs"].values():
                self.assertEqual(out, case["outputs"]["A/unset"])
                self.assertEqual(len(out["ids"]), 4)
                self.assertEqual(len(out["logits_sha256_le_f32"]), 4)
                for digest in out["logits_sha256_le_f32"]:
                    self.assertRegex(digest, r"^[0-9a-f]{64}$")
            if model == "llama32-3b":
                previous = json.loads((PRIOR / "cli.json").read_bytes())
                golden_cli = next(
                    c for c in previous["cases"] if c["model"] == model and c["q4_neon"] == ""
                )
                self.assertEqual(case["outputs"]["A/unset"], golden_cli["outputs"]["B"])
            seen.add((model, storage))
        self.assertEqual(seen, {(m, "q4-mixed") for m in SPEC["models"]} | {("gpt2", "q4")})

    def test_projection_screens(self):
        manifest = json.loads((HERE / "micro-builds.json").read_bytes())
        for mode in MODES:
            records = list(map(json.loads, (HERE / (mode + ".jsonl")).read_bytes().splitlines()))
            self.assertEqual(
                [(r["round"], r["arm"]) for r in records],
                [(i, a) for i, order in enumerate(ORDERS) for a in order],
            )
            for r in records:
                version = "reference" if r["arm"] == "A" or mode == "native-vs-go" else mode
                self.assertEqual(r["binary"], manifest[version]["sha256"])
                self.assertEqual(
                    len(re.findall(r"^BenchmarkM4Q4Dot/.*?\s12\s+[1-9]\d* ns/op", r["raw"], re.M)), 12
                )

    def test_profiles(self):
        profiles = json.loads((HERE / "profiles/summary.json").read_bytes())
        raw = assess("llama32-3b", HERE / "llama32-3b.jsonl")["profile_sha256"]
        self.assertEqual(set(raw), set(profiles))
        for key, sample in profiles.items():
            self.assertEqual(raw[key], sample["original_sha256"])
            self.assertEqual(probe.sha(HERE / "profiles" / (key + ".pb.gz")), sample["published_sha256"])
            self.assertEqual(sum(sample["flat_cpu_ms"].values()), sample["total_cpu_ms"])
            self.assertGreater(
                sample["scalar_dot_cpu_ms" if key.startswith("A") else "native_dot_cpu_ms"], 0
            )


if __name__ == "__main__":
    unittest.main()
