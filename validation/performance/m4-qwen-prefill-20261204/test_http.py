# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Offline regression tests for the frozen HTTP receipt and exact timing gates."""
from copy import deepcopy
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import http_collect as http


def response(length, token):
    tokens = [{"token_id":token, "text":" word"}]
    done = dict(text=" word", token_ids=[token], prompt_tokens=length, completion_tokens=1, finish_reason="length")
    return tokens, done


def clean_health():
    fields = ("submitted completed canceled failed rejected active queue kv_reserved_bytes kv_allocated_bytes "
              "input_tokens generated_tokens ticks slow_consumers peak_tick_tokens released computing admission_used "
              "workspace_float_bytes prefix_hits prefix_tokens_reused prefix_bytes")
    return dict(status="ok", parameters=http.SPEC["parameters"], stats=dict.fromkeys(fields.split(),0) | {"kernel_workers":4})


def fixture(directory):
    freeze = directory / "http-freeze.json"
    freeze.write_bytes((http.HERE / freeze.name).read_bytes())
    memory = {"free_percent":65,"swapouts":27}
    rows = []
    clock = 1000

    def emit(event, **fields):
        nonlocal clock
        clock += 1000
        rows.append(deepcopy(dict(event=event, time_ns=clock, memory=memory, **fields)))

    emit("start", freeze=http.probe.sha(freeze), initial=memory)
    for wave, order in enumerate(http.SPEC["waves"]):
        states = {a:clean_health() for a in order}
        pids = {a:10*(wave+1)+i for i,a in enumerate(order)}
        for a in order:
            emit("ready", wave=wave, arm=a, pid=pids[a], health=states[a])
        for event,n,k in [("warm",8,1), *(("timed",n,k) for n,k in http.cells(wave))]:
            for a in order:
                before = deepcopy(states[a])
                after = states[a]["stats"]
                for key in ("submitted","completed","released","generated_tokens"):
                    after[key] += k
                after["ticks"] += (n+31)//32
                after["input_tokens"] += n*k
                after["peak_tick_tokens"] = max(after["peak_tick_tokens"],k*min(n,32))
                after["kv_allocated_bytes"] = 4096  # freed pages retained by the pool
                responses = []
                for s in range(k):
                    t, d = response(n, 10+s)
                    begin = clock+10+s
                    first = begin+(98 if a=="B" else 100)
                    responses.append(dict(session=s,payload_sha256=http.workload_hash(n,s),begin=begin,first=first,
                                          end=first+1,heartbeats=1,tokens=t,done=d))
                emit(event, wave=wave, arm=a, pid=pids[a], length=n, sessions=k, before=before,
                     after=states[a], responses=responses)
        for a in order:
            emit("stopped", wave=wave, arm=a, pid=pids[a], health=states[a], code=0)
    emit("complete")
    return rows


class TTFT(unittest.TestCase):
    def test_stream_start_is_a_token_event(self):
        tokens, done = response(128,0)
        def frame(kind, value):
            return (f"event: {kind}\ndata: {json.dumps(value)}\n\n").encode()
        stream = b": keep-alive\n\n"*3+frame("token",tokens[0])+frame("done",done)
        parsed = http.read_stream(BytesIO(stream),128,iter([11,22,33]).__next__)
        self.assertEqual((parsed["first"],parsed["end"],parsed["heartbeats"]),(11,33,3))
        for bad in (stream[:-1], stream.split(b"event: token")[0], stream.replace(b"token_id",b"absent"),
                    stream+frame("token",tokens[0]), stream+b": keep-alive\n\n",
                    stream.replace(b" word",b""), stream.replace(b"event: token",b"event: error")):
            with self.assertRaises(ValueError):
                http.read_stream(BytesIO(bad),128)

    def test_exact_long_and_short_edges(self):
        for n, frac in [(4096,Fraction(98,100)),(128,Fraction(105,100))]:
            pair = dict(A=Fraction(1), B=frac)
            self.assertTrue(http.assess([pair,pair], n)["passed"])
            self.assertFalse(http.assess([pair,pair|dict(B=frac+Fraction(1,10**30))],n)["passed"])
        self.assertFalse(http.assess([dict(A=Fraction(1),B=Fraction(9,10)),dict(A=1,B=Fraction(1))],4096)["passed"])

    def test_journal_checks(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            original = fixture(directory)
            def replay(rows):
                (directory/"http.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
                return http.score(directory)
            score = replay(original)
            self.assertEqual((score["passed"],len(score["ordered"])),(True,24))

            def issued(rows):
                return next(r for r in rows if r["event"]=="timed" and r["length"]==128 and r["sessions"]==2)
            def serialized(rows):
                r = issued(rows)
                r["after"]["stats"]["ticks"] = r["before"]["stats"]["ticks"]+8
            def nonoverlap(rows):
                req = issued(rows)["responses"]
                req[1]["begin"] = req[0]["first"]
            def substitution(rows):
                r = issued(rows)["responses"][0]
                r["tokens"], r["done"] = response(128,23)
            def bad_length(rows):
                issued(rows)["responses"][1]["done"]["prompt_tokens"] = 127
            def relabel(rows):
                issued(rows)["responses"][1]["payload_sha256"] = http.workload_hash(128,0)
            def swapped(rows):
                rows[-1]["memory"]["swapouts"] += 1
            def changed_pid(rows):
                issued(rows)["pid"] = 3021
            for mutation in [serialized,nonoverlap,substitution,bad_length,relabel,swapped,changed_pid,lambda rows:rows.pop()]:
                rows = deepcopy(original)
                mutation(rows)
                with self.subTest(mutation=mutation.__name__),self.assertRaises(ValueError):
                    replay(rows)


if __name__ == "__main__":
    unittest.main()
