# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import unittest
from unittest.mock import patch

from compare import phase, probe, wait_for_memory


def reading(free, swapouts):
    return {"free_percent": free, "swapouts": swapouts}


class PreflightTest(unittest.TestCase):
    @patch("compare.time.sleep")
    def test_wait_for_two_stable_readings(self, sleep):
        minimum = phase.fixed.MIN_FREE_PERCENT
        samples = [reading(minimum, 3), reading(minimum, 4),
                   reading(minimum - 1, 4), reading(minimum, 4), reading(minimum, 4)]
        with patch.object(probe, "memory", side_effect=samples):
            self.assertEqual(wait_for_memory(), samples[-1])
        self.assertEqual(sleep.call_count, 4)

    @patch("compare.time.sleep")
    def test_memory_never_settles(self, sleep):
        with patch.object(probe, "memory", return_value=reading(0, 0)):
            with self.assertRaisesRegex(RuntimeError, "insufficient memory"):
                wait_for_memory()
        self.assertEqual(sleep.call_count, 60)

    def test_swap_during_measurement_invalidates_the_run(self):
        with self.assertRaisesRegex(ValueError, "memory guard"):
            phase.fixed.check_memory(reading(50, 2), reading(50, 1))
