# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SAMEKV=Path(__file__).resolve().parent/"samekv"


def replay(archive):
    return subprocess.run([sys.executable,"-B","-S",str(SAMEKV/"replay.py"),str(archive)],
                          capture_output=True,text=True)


class CanonicalKVTest(unittest.TestCase):
    def test_archive_replays(self):
        run=replay(SAMEKV)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout),json.loads((SAMEKV/"result.json").read_bytes()))

    def test_foreign_snapshot_and_decode_logits_are_rejected(self):
        rows=list(map(json.loads,(SAMEKV/"samekv.jsonl").read_bytes().splitlines()))
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            for arm in ("A","C"):
                (folder/(arm+".json")).write_bytes((SAMEKV/(arm+".json")).read_bytes())
            for index,field in [(next(i for i,r in enumerate(rows) if r["event"]=="load"),"file_sha256"),
                                (next(i for i,r in enumerate(rows) if r["event"]=="timed"),"signature")]:
                with self.subTest(field=field):
                    changed=json.loads(json.dumps(rows[index]))
                    if field=="signature":
                        changed["reply"][field]["logits"][3]="f"*64
                    else:
                        changed["reply"][field]="f"*64
                    journal=rows[:index]+[changed]+rows[index+1:]
                    (folder/"samekv.jsonl").write_text("\n".join(map(json.dumps,journal))+"\n")
                    self.assertNotEqual(replay(folder).returncode,0)
