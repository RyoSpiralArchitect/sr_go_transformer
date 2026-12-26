# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
from hashlib import sha256
from io import BytesIO
import unittest
from unittest.mock import patch

import verify_snapshot as snapshot


class SnapshotTest(unittest.TestCase):
    def test_digest_order_and_truncation(self):
        # Two sessions with two pages each, two layers, two tokens per page.
        with patch.multiple(snapshot, LAYERS=2, PLANE_BYTES=2, ROW_BYTES=1):
            data = b"acbdegfhikjlmonpACBDEGFHIKJLMONP"
            canonical = b"abcdijklefghmnopABCDIJKLEFGHMNOP"
            self.assertEqual(snapshot.live_kv(BytesIO(data), 2, 2), sha256(canonical).hexdigest())
            with self.assertRaisesRegex(ValueError, "truncated KV"):
                snapshot.live_kv(BytesIO(data[:-1]), 2, 2)
