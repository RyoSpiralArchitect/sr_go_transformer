# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from study_release import check_caller_routes, read, replay


class IsolatedQwenPublicationTest(unittest.TestCase):
    def test_raw_replays_select_the_published_runtime(self):
        study = Path(__file__).resolve().parent
        self.assertEqual(replay(study), read(study/"decision.json"))

    def test_altered_caller_receipt(self):
        study = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "http").mkdir()
            for name in ("caller_routes_test.go.txt", "check_caller_routes.py", "http/http-freeze.json"):
                shutil.copyfile(study / name, folder / name)
            path = folder / "caller-routes.json"
            for key in ("cells", "fixture_sha256", "production_sha256"):
                with self.subTest(key=key):
                    changed = read(study / path.name)
                    if key == "cells":
                        changed[key][0]["one_row_decodes"] -= 1
                    else:
                        changed[key] = "0" * 64
                    path.write_text(json.dumps(changed))
                    with self.assertRaises(ValueError):
                        check_caller_routes(folder)
            changed = read(study / path.name)
            changed["instrumented_sha256"] = "0" * 64
            path.write_text(json.dumps(changed, indent=2) + "\n")
            published = read(study / "decision.json")["caller_routes_sha256"]
            self.assertNotEqual(check_caller_routes(folder), published)
