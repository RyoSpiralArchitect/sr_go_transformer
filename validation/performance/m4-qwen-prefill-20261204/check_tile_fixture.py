#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Run the two-fork regression with one synthetic layer and no model download."""
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

import tile
import tile_v2


def main():
    archive = subprocess.check_output(["git", "archive", tile.BASE, "--", "cmd/monolith", "go.mod", "go.sum"], cwd=tile.ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)
        with tarfile.open(fileobj=BytesIO(archive)) as tar:
            for member in tar:
                if member.isfile():
                    path = src / member.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(tar.extractfile(member).read())
        pkg = src / "cmd/monolith"
        tile_v2.fixture(pkg, "ordinary")
        shutil.copyfile(tile.HERE / "tile_fixture_test.go.txt", pkg / "workspace_fixture_test.go")
        subprocess.run(["go", "test", "-trimpath", "-buildvcs=false", "-run", "^TestResidentTileWorkspaceReuse$",
                        "-count=1", "./cmd/monolith"], cwd=src, env=tile.probe.isolated_go_environment(), check=True)


if __name__ == "__main__":
    main()
