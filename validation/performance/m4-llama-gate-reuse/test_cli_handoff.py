# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0

import json
import sys
import unittest
from unittest.mock import patch

with patch.object(sys, "path", sys.path.copy()):
    from order.residency.attention.confirm.cli import generate, parity, replay


class GenerationReceipts(unittest.TestCase):
    def test_recovery(self):
        readings = [dict(offset=i * 5_000_000_000, memory=dict(free_percent=50)) for i in range(14)]
        self.assertTrue(generate.recovered(readings))
        self.assertFalse(generate.recovered(readings[:12]))
        with patch.dict(readings[1]["memory"], free_percent=49):
            self.assertFalse(generate.recovered(readings))
        with patch.dict(readings[0]["memory"], free_percent=49):
            self.assertTrue(generate.recovered(readings))
        with patch.dict(readings[-1], offset=64_999_999_999):
            self.assertFalse(generate.recovered(readings))
        self.assertEqual(len(replay.interrupted()), 2)

    def test_completion(self):
        v = dict(
            text="hello", token_ids=[12, 13], prompt_tokens=1024, completion_tokens=2, finish_reason="eos"
        )
        result = generate.output(json.dumps(v).encode())
        self.assertEqual(result["completion"], 2)
        for wrong in (
            dict(prompt_tokens=1023),
            dict(completion_tokens=1, token_ids=[1]),
            dict(token_ids=[1, 128256]),
            dict(token_ids=[True, 33]),
            dict(finish_reason="length"),
            dict(completion_tokens=3),
            dict(padding="unexpected"),
        ):
            with patch.dict(v, wrong), self.assertRaises(ValueError):
                generate.output(json.dumps(v).encode())

    def test_stopped_output_check(self):
        folder = replay.HERE / "parity"
        with self.assertRaises(ValueError):
            parity.verify(folder)
        result = parity.verify(folder, allow_stop=True)
        self.assertEqual(result, json.loads((folder / "result.json").read_text()))
        self.assertIsNone(result["signature"])
        self.assertEqual(result["stopped"]["memory"]["swapouts"], 85512)
        self.assertEqual(parity.expected()["raw"], generate.initial_response())

    def test_expired_before_launch(self):
        rows = [json.loads(r) for r in (replay.HERE / "expired/journal.jsonl").read_text().splitlines()]
        self.assertEqual(replay.expired(rows)["readings"], 120)
        with patch.dict(rows[1], dict(event="start")), self.assertRaises(ValueError):
            replay.expired(rows)
        with self.assertRaises(ValueError):
            replay.expired(rows[:-1])
        for r in rows[1:14]:
            r["memory"]["free_percent"] = 50
        with self.assertRaises(ValueError):
            replay.expired(rows)

    def test_synthetic_sequences(self):
        # Exercise the success parser in memory. The recorded restart never launched a process.
        for batch in (1, 2):
            rows = []

            def save(event, **fields):
                rows.append(
                    dict(
                        event=event,
                        power=generate.collect.settle.AC,
                        low_power=0,
                        offset=len(rows) * 5_000_000_000,
                        memory=dict(free_percent=50, swapouts=1),
                        **fields,
                    )
                )

            save(
                "before",
                initial=dict(free_percent=50, swapouts=1),
                batch=batch,
                config=replay.probe.sha(replay.HERE / "config.json"),
            )
            for arm in "MF" if batch == 1 else "FM":
                for _ in range(13):
                    save("recovery", arm=arm)
                save("start", arm=arm)
                save("running", arm=arm)
                save(
                    "exit",
                    arm=arm,
                    usage=dict(
                        exit=0,
                        ns=8_000_000_000,
                        user_s=1,
                        system_s=0,
                        peak_rss_bytes=1,
                        major_faults=0,
                        block_inputs=0,
                    ),
                )
                save(
                    "completion",
                    arm=arm,
                    prompt=1024,
                    completion=64,
                    finish="length",
                    raw=generate.initial_response(),
                    text="2" * 64,
                    ids="3" * 64,
                )
            save("after")
            result = replay.read(rows, batch)
            self.assertEqual(result["order"], "MF" if batch == 1 else "FM")
            start = next(r for r in rows if r["event"] == "start")
            recovery = next(r for r in rows if r["event"] == "recovery")
            guard = next(r for r in rows if r["event"] == "running")
            end = next(r for r in rows if r["event"] == "exit")
            last = rows[-2]
            for obj, bad in (
                (recovery, dict(arm="?")),
                (start["memory"], dict(free_percent=49)),
                (start, dict(arm="?")),
                (end["usage"], dict(exit=1)),
                (end["usage"], dict(ns=10**22)),
                (guard, dict(low_power=1)),
                (guard["memory"], dict(swapouts=guard["memory"]["swapouts"] + 1)),
                (last, dict(ids="0" * 64)),
                (last, dict(prompt=1023)),
            ):
                with patch.dict(obj, bad), self.assertRaises(ValueError):
                    replay.read(rows, batch)
            with self.assertRaises(ValueError):
                replay.read(rows[:-1], batch)

    def test_score(self):
        r = replay.score()
        self.assertEqual(r, json.loads((replay.HERE / "result.json").read_text()))
        self.assertEqual(r["pairs"], [])
        self.assertEqual(r["recovery_timeout"]["peak_free"], 50)
