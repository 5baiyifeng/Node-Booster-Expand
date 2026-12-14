# SPDX-FileCopyrightText: 2026 LaTeX to Expression contributors
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Create the distributable extension zip.

The archive stores ``blender_manifest.toml`` at its root so Blender's
"Install from Disk" can import it directly.
"""

from __future__ import annotations

import os
import re
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")

RUNTIME_FILES = [
    "__init__.py",
    "blender_manifest.toml",
    "latex_parser.py",
    "node.py",
    "bridge.py",
    "dg_common.py",
    "dg_vector_field.py",
    "dg_geodesic.py",
    "dg_coordinates.py",
    "dg_intrinsic.py",
    "dg_globals.py",
    "dg_camera.py",
    "dg_menus.py",
    "i18n.py",
    "README.md",
    "LICENSE",
]


def read_version() -> str:
    manifest = os.path.join(ROOT, "blender_manifest.toml")
    with open(manifest, "r", encoding="utf-8") as handle:
        text = handle.read()
    match = re.search(r'^\s*version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise RuntimeError("blender_manifest.toml has no version")
    return match.group(1)


def main() -> None:
    version = read_version()
    os.makedirs(DIST, exist_ok=True)
    output = os.path.join(DIST, f"Node-Booster-Expand-{version}.zip")

    missing = [name for name in RUNTIME_FILES if not os.path.isfile(os.path.join(ROOT, name))]
    if missing:
        raise RuntimeError(f"Missing runtime files: {missing}")

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in RUNTIME_FILES:
            archive.write(os.path.join(ROOT, name), arcname=name)

    print(output)
    with zipfile.ZipFile(output) as archive:
        for info in archive.infolist():
            print(f"  {info.filename:28} {info.file_size:7} bytes")


if __name__ == "__main__":
    main()
