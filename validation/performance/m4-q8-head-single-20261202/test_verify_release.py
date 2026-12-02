# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import hashlib
import unittest
from unittest.mock import patch

import verify_release


class ReleaseIdentity(unittest.TestCase):
    def test_changed_added_and_missing_sources(self):
        tree = (b"100644 blob 11\tcmd/monolith/extra.s\0"
                b"100644 blob 22\tcmd/monolith/example_test.go\0"
                b"100644 blob 33\tgo.mod\0")
        manifest = {"sources": {"go.mod": hashlib.sha256(b"expected module").hexdigest(),
                                "go.sum": hashlib.sha256(b"sum").hexdigest(),
                                "cmd/monolith/probe_test.go": "fixture"}}
        with patch.object(verify_release, "git", side_effect=[b"abc", tree, b"assembly", b"other module"]):
            with self.assertRaisesRegex(ValueError, r"^release source mismatch: cmd/monolith/extra\.s, go\.mod, go\.sum$"):
                verify_release.verify("HEAD", manifest)
