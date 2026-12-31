# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Check both the historical manifest and the exact reviewed integration."""
from hashlib import sha256
import json
import subprocess

from stagger import require

MAIN = "cmd/monolith/monolith.go"
LINUX_PAIR = {
    "cmd/monolith/q8_head_linux_amd64.go":
        "961bea3ac08aaf738028a37c7aa024c03655af457724452596fdd9d7e3154d52",
    "cmd/monolith/q8_head_linux_amd64.s":
        "979b3555e500ae6164627bfa4f0351dfc0a174f40fafd13778379ad13e39ce33",
}


def historical(blob):
    # Reconstruct the measured engine by reversing only the cancellation
    # counter move. Any other difference must fail the historical checksum.
    added = (b"\t\t\t\t// The rows have been copied even if the follower cancels\n"
             b"\t\t\t\t// before the actor processes its result.\n"
             b"\t\t\t\te.stats.CoalescedTokens.Add(int64(counts[1]))\n")
    point = b"\t\t\t\t\te.stats.InputTokens.Add(int64(counts[i]))\n"
    removed = b"\t\t\t\t} else {\n\t\t\t\t\te.stats.CoalescedTokens.Add(int64(counts[i]))\n"
    require(blob.count(added) == 1 and blob.count(point) == 1, "unexpected accounting change")
    return blob.replace(added, b"").replace(point, point + removed)


def check(measured, observed, manifest, reviewed, blob):
    digest = sha256(json.dumps(measured, sort_keys=True, separators=(",", ":")).encode())
    require(digest.hexdigest() == manifest, "different measured source inventory")
    require(sha256(blob).hexdigest() == observed.get(MAIN), "engine source digest")
    if observed == measured:
        return "exact measured sources"
    expected = {**measured, **LINUX_PAIR, MAIN: reviewed}
    require(observed == expected, "different production sources")
    require(sha256(historical(blob)).hexdigest() == measured[MAIN],
            "changes outside cancellation accounting")
    return "reviewed integration (historical performance only)"


def verify(root, measured, manifest, reviewed, committed):
    import audit
    if committed:
        observed = audit.committed_sources(root)
        blob = subprocess.check_output(["git", "show", "HEAD:" + MAIN], cwd=root)
    else:
        observed = audit.current_sources(root)
        blob = (root / MAIN).read_bytes()
    print("Source check", check(measured, observed, manifest, reviewed, blob))
