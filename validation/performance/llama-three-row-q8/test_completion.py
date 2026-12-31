# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""A stage may use only a complete, matching predecessor."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import checks
import collect
import recheck
import study

study.paths(Path(__file__).resolve().parents[3])
import mac_probe
import screen


class Completion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.record = recheck.load()
        cls.ref = screen.reference()
        cls.captures = cls.data["captures"]
        cls.vectors = cls.data["vector_digests"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bits, self.head = self.root / "bits", self.root / "head"
        for name, folder in (("bits", self.bits), ("isolated", self.head)):
            (folder / "run").mkdir(parents=True)
            trial = self.data["runs"][name]
            (folder / "run/host.jsonl").write_text(trial["host"])
            (folder / "run/output.log").write_text(trial["log"])
            collect.write(folder / "build.json", self.data["builds"]["bits"])
            for side in ("before", "after"):
                collect.write(folder / (side + ".json"),
                              dict(inputs=self.ref[0], model=screen.admission.load()[0]["model"]))
        (self.bits / "vectors").mkdir()
        collect.write(self.bits / "vectors/rows.json", self.captures)
        collect.write(self.bits / "result.json", dict(streams=42, logits=336, inputs=20,
                      distinct_inputs=17, default_calls=14, new_calls=20, slots=4))
        collect.write(self.head / "result.json", self.record["results"]["isolated"])
        # Raw activations are private. Only the private file reader is stubbed.
        stub = patch.object(checks, "private_inputs", return_value=self.vectors)
        stub.start()
        self.addCleanup(stub.stop)

    def test_completed_pair(self):
        captures, vectors = collect.check_bits(self.bits, self.ref)
        result = collect.check_isolated(self.head, self.ref, captures, vectors)
        self.assertEqual(result, self.record["results"]["isolated"])

    def test_isolated_logs_alone_are_insufficient(self):
        for label in ("build", "before", "after", "result"):
            (self.head / (label + ".json")).unlink()
        with self.assertRaisesRegex(ValueError, "completion"):
            collect.check_isolated(self.head, self.ref, self.captures, self.vectors)

    def reject_before_start(self):
        args = SimpleNamespace(stage="actor", bits=self.bits, isolated=self.head,
                               build=self.root / "absent", folder=self.root / "next",
                               revision=recheck.REVISION)
        with patch.object(mac_probe, "collect") as run, patch.object(collect, "assets") as hash_model:
            with self.assertRaisesRegex(ValueError, "completion|assets|build identity|stored result"):
                collect.launch(args)
            run.assert_not_called()
            hash_model.assert_not_called()
        self.assertFalse(args.folder.exists())

    def test_each_missing_file(self):
        for folder in (self.bits, self.head):
            for name in ("build", "before", "after", "result"):
                with self.subTest(stage=folder.name, name=name):
                    p = folder / (name + ".json")
                    saved = p.read_bytes()
                    p.unlink()
                    try:
                        self.reject_before_start()
                    finally:
                        p.write_bytes(saved)

    def test_mismatched_metadata(self):
        for folder in (self.bits, self.head):
            for name, key in (("build", "revision"), ("build", "program"), ("build", "plan"),
                              ("build", "source"), ("before", "inputs"), ("after", "model"),
                              ("result", "streams" if folder == self.bits else "missed")):
                with self.subTest(stage=folder.name, field=key):
                    path = folder / (name + ".json")
                    saved = path.read_bytes()
                    row = json.loads(saved)
                    row[key] = "changed"
                    path.write_text(json.dumps(row))
                    try:
                        self.reject_before_start()
                    finally:
                        path.write_bytes(saved)

    def test_wrong_assets_agree_with_each_other(self):
        for name in ("before", "after"):
            path = self.head / (name + ".json")
            raw = json.loads(path.read_bytes())
            raw["model"]["config.json"] = "0"*64
            path.write_text(json.dumps(raw))
        self.reject_before_start()

    def test_control_build_cannot_change(self):
        both = deepcopy(self.data["builds"]["bits"])
        both["program"] = "f"*64
        for folder in (self.bits, self.head):
            (folder / "build.json").write_text(json.dumps(both))
        self.reject_before_start()

    def test_completion_lost_during_wait(self):
        args = SimpleNamespace(stage="actor", bits=self.bits, isolated=self.head,
                               build=self.root / "build", folder=self.root / "actor",
                               model=self.root, inputs=self.root, wait=0, revision=recheck.REVISION)

        def lose_after_file(*_):
            (self.head / "after.json").unlink()

        with patch.object(mac_probe, "collect") as run, \
                patch.object(collect, "verify_build", return_value=self.data["builds"]["actor"]), \
                patch.object(collect, "assets", return_value={}), \
                patch.object(collect, "wait_host", side_effect=lose_after_file):
            with self.assertRaisesRegex(ValueError, "missing prerequisite completion"):
                collect.launch(args)
            run.assert_not_called()

    def test_build_kind_is_bound(self):
        for expected, other in (("actor", "bits"), ("bits", "actor")):
            with self.assertRaisesRegex(ValueError, "build identity"):
                collect.check_build(self.data["builds"][other], expected)


if __name__ == "__main__":
    unittest.main()
