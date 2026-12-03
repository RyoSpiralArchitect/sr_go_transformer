#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Verify the integration tree of the PR or push that introduces the Q8 widening decision."""
import argparse

from ordinary_gate import HERE, decision, head, require
from verify_release import verify


def verify_publication(ref):
    result = decision(HERE / "ordinary", HERE / "screen.jsonl")
    require(result == head.read(HERE / "decision.json"), "published decision differs from replay")
    # The ordinary build manifest calls the screened D binary B.
    label = {"A": "A", "D": "B"}[result["shipped"]]
    revision = verify(ref, head.read(HERE / "builds.json")[label])
    return f"{revision} matches arm {result['shipped']}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ref", help="publication commit to check")
    print(verify_publication(parser.parse_args().ref))
